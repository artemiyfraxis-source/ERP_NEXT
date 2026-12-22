"""Перенумерация реестра СИ по категориям (владелец 04.12.2026): ИО и ВО получают свои серии.

    python -m app.workflows.instrument_renumber [--apply]

До 0240 все записи реестра нумеровались «СИ.NNN». Запись, у которой префикс номера не совпадает с категорией
(принадлежность «СИ.035» категории ВО), получает следующий свободный номер своей серии: «ВО.001», «ИО.001»…
Порядок — по прежнему номеру; свободный номер считается и по живым номерам, и по истории (0241), так что прежний
номер никогда не выдаётся снова. Нестандартные номера («СИ-014») не трогаются и попадают в отчёт.

По умолчанию — проверка без записи (ERP_DATABASE_URL). --apply — одна транзакция под блокировкой реестра: новый
номер, строка истории (прежний номер остаётся псевдонимом записи) и событие аудита `production.instrument_renumbered`
на каждую запись, версия записи +1. Повторный запуск ничего не планирует.

В той же транзакции живой текст со старыми номерами (БД.ОБ, оборудование шаблонов БД.ТК, шаблоны и черновики
операционных карт, черновики генератора и сборок, невыданные выдачи ТД и черновики ЭТК) переписывается «прежний →
новый» общим механизмом `equipment_inventory_rewrite`; проверка без записи показывает, что изменится. Выданные ЭТК не
правятся на месте: их документы и ревизии заморожены; перенумерация (и запись шаблонов и справочников) ставит запрос
автоматического обновления ЭТК (`etk_refresh`), и оно выпускает новые ревизии. Если прежний номер из истории совпадает
с живым (другое написание), скрипт отказывает и ничего не пишет. Архивные строки, паспорта, сеансы и проверки ВАЦ и байты
этикеток не меняются. Отчёт перечисляет напечатанные этикетки со старым номером (перепечатать) и сомнительные задания.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field as dc_field, replace
from datetime import datetime
from typing import Iterable, Sequence
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import String, Uuid, column, inspect, select, table
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.modules.production.infrastructure import ProductionInstrumentRow, SqlAlchemyInstrumentRepository
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.instrument_number_history import (
    TABLE as HISTORY_TABLE, InstrumentNumberHistoryRow, record_number_change,
)
from app.modules.production.quality import INSTRUMENT_RENUMBERED
from app.modules.production.traceability import InstrumentCategory, MeasurementInstrument, instrument_number_key
from app.modules.techcards.infrastructure import RefreshRequestRow
from app.shared.clock import moscow_now
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, SqlAlchemyAuditRepository
from app.workflows.equipment_inventory_rewrite import (
    LIVE_COLUMNS, InventoryChange, Replacements, Report as TextReport, apply_patches, begin_transaction, plan_rewrites,
)
from app.workflows.etk_refresh import REASON_REFERENCE

AUDIT_EVENT = INSTRUMENT_RENUMBERED
LABEL_EVENT = "production.instrument_label_queued"
ACTOR = Actor(id=uuid5(NAMESPACE_URL, "erp-next:instrument-renumber"), name="Перенумерация ИО/ВО", department="ERP")
STANDARD = re.compile(r"(СИ|ИО|ВО)\.([0-9]{3,})")
LOOSE_PREFIX = re.compile(r"\s*([A-ZА-ЯЁ]+)")
DOUBTFUL_STATUSES = frozenset({"spooled", "unknown", "taken"})
# Только чтение статуса задания печати: без ORM-модели склада (её внешние ключи тянут таблицы агентов и маркировки).
LABEL_JOBS = table("warehouse_label_jobs", column("id", Uuid()), column("status", String()))
QUEUED_STATUSES = frozenset({"pending"})


@dataclass(frozen=True)
class Rename:
    instrument_id: UUID
    old: str
    new: str
    category: str
    name: str


@dataclass(frozen=True)
class Skipped:
    instrument_id: UUID
    number: str
    category: str
    name: str
    reason: str


@dataclass(frozen=True)
class LabelJob:
    instrument_id: UUID
    number: str  # номер на этикетке
    current: str  # номер записи сейчас (после перенумерации — новый)
    job_id: UUID | None
    status: str
    queued_at: datetime


@dataclass
class RenumberReport:
    renames: list[Rename] = dc_field(default_factory=list)
    skipped: list[Skipped] = dc_field(default_factory=list)
    reprint: list[LabelJob] = dc_field(default_factory=list)
    doubtful: list[LabelJob] = dc_field(default_factory=list)
    queued: list[LabelJob] = dc_field(default_factory=list)
    text: TextReport = dc_field(default_factory=TextReport)
    text_rows: list[tuple[str, str, str]] = dc_field(default_factory=list)  # таблица, ключ строки, что в ней


def _key(number: str) -> str:
    return "".join(str(number or "").split()).casefold()


def plan_renames(instruments: Sequence[MeasurementInstrument], retired: Iterable[str]) -> tuple[list[Rename], list[Skipped]]:
    """Сопоставление «прежний → новый»: записи, у которых префикс номера ≠ категории, по возрастанию прежнего номера
    получают следующие свободные номера серии своей категории. ValueError — коллизия (план не применяется)."""
    retired = list(retired)
    retired_keys = {_key(number) for number in retired}
    taken = {_key(item.inventory_number) for item in instruments} | retired_keys
    top: dict[str, int] = {category.value: 0 for category in InstrumentCategory}
    for number in [item.inventory_number for item in instruments] + retired:
        if (match := STANDARD.fullmatch(number)) is not None:
            top[match[1]] = max(top[match[1]], int(match[2]))
    candidates, skipped = [], []
    for item in instruments:
        category = item.category.value
        match = STANDARD.fullmatch(item.inventory_number)
        if match is None:
            loose = LOOSE_PREFIX.match(item.inventory_number.upper())
            if loose is None or loose[1] != category:
                skipped.append(Skipped(item.id, item.inventory_number, category, item.name,
                                       f"нестандартный номер — категория {category}; переименуйте вручную"))
            continue
        if match[1] != category:
            candidates.append((match[1], int(match[2]), item))
    renames = []
    planned: set[str] = set()
    for _prefix, _value, item in sorted(candidates, key=lambda entry: (entry[0], entry[1], entry[2].inventory_number)):
        category = item.category.value
        top[category] += 1
        new = f"{category}.{top[category]:03d}"
        if _key(new) in taken or _key(new) in planned:
            raise ValueError(f"Коллизия: номер {new} для {item.inventory_number} уже занят или был выдан раньше")
        if _key(item.inventory_number) in retired_keys:
            raise ValueError(f"Коллизия: номер {item.inventory_number} уже записан в истории номеров другой записи")
        planned.add(_key(new))
        renames.append(Rename(item.id, item.inventory_number, new, category, item.name))
    return renames, skipped


def _label_report(session: Session, current: dict[UUID, str], report: RenumberReport) -> None:
    """Этикетки со старым номером у перенумерованных записей: напечатанные — перепечатать (если после них не
    напечатана этикетка с новым номером), spooled/unknown/taken — сомнительные, pending — напечатаются со старым."""
    if not current:
        return
    events = session.scalars(select(AuditEventRow).where(
        AuditEventRow.event_type == LABEL_EVENT, AuditEventRow.aggregate_id.in_(list(current)),
    ).order_by(AuditEventRow.occurred_at)).all()
    job_ids = {UUID(job) for event in events for job in (event.details or {}).get("job_ids", [])}
    jobs = dict(session.execute(select(LABEL_JOBS.c.id, LABEL_JOBS.c.status)
                                .where(LABEL_JOBS.c.id.in_(list(job_ids)))).all()) if job_ids else {}
    # Ждущее задание может стоять в двух событиях (печать при молчащем принтере оставляет его в очереди) — считается раз,
    # по последнему. Снятые с очереди (`removed_job_ids`) не печатались вовсе.
    latest = {(event.aggregate_id, job): event for event in events for job in (event.details or {}).get("job_ids", [])}
    removed = {job for event in events for job in (event.details or {}).get("removed_job_ids", [])}
    labels: dict[UUID, list[LabelJob]] = {}
    for (instrument_id, job), event in latest.items():
        if job not in removed:
            labels.setdefault(instrument_id, []).append(LabelJob(
                instrument_id, str((event.details or {}).get("inventory_number") or ""), current[instrument_id], UUID(job),
                jobs.get(UUID(job), "не найдено"), event.occurred_at))
    for instrument_id, items in labels.items():
        target = _key(current[instrument_id])
        last_new = max((item.queued_at for item in items if _key(item.number) == target and item.status == "printed"),
                       default=None)
        for item in items:
            if _key(item.number) == target or (last_new is not None and item.queued_at <= last_new):
                continue
            if item.status == "printed":
                report.reprint.append(item)
            elif item.status in QUEUED_STATUSES:
                report.queued.append(item)
            elif item.status in DOUBTFUL_STATUSES or item.status == "не найдено":
                report.doubtful.append(item)


def row_key(row: object) -> str:
    """Ключ строки любой таблицы: у оборудования шаблонов БД.ТК он составной («us-weld-уз-сварка/1»), а не id."""
    return "/".join(str(part) for part in inspect(row).identity or ())


def _text_plan(session: Session, aliases: dict[str, tuple[UUID, str, str]], report: RenumberReport) -> list:
    """Где живой текст держит прежние номера и как он станет: правки строк (пишет `run` только с --apply). Выданные ЭТК
    — только счётчик: документ заморожен, входы и правки технолога правятся, новую ревизию выпускает `etk_refresh`."""
    if not aliases:
        return []
    changes = [InventoryChange(instrument_id, old, new, name) for old, (instrument_id, new, name) in aliases.items()]
    patches = plan_rewrites(session, Replacements(changes, []), report.text, field_updates={})
    for row, values in patches:
        label = str(getattr(row, "display_text", "") or getattr(row, "name", "") or getattr(row, "title", "")
                    or getattr(row, "tool_name", "") or "")
        written = sorted(set(values) & {name for _model, names in LIVE_COLUMNS for name in names})
        report.text_rows.append((row.__tablename__, row_key(row), f"{label[:80]} [{', '.join(written)}]"))
    return patches


def run(engine: Engine, *, apply: bool = False) -> RenumberReport:
    with Session(engine, autoflush=False) as session:
        begin_transaction(session, apply=apply, extra_tables=(ProductionInstrumentRow.__tablename__, HISTORY_TABLE))
        repository = SqlAlchemyInstrumentRepository(session)
        if apply:
            repository.lock_tree()
        instruments = repository.list()
        history = list(session.scalars(select(InstrumentNumberHistoryRow)))
        _refuse_alias_clashes(instruments, history)
        report = RenumberReport()
        report.renames, report.skipped = plan_renames(instruments, [row.old_number for row in history])
        by_id = {item.id: item for item in instruments}
        current = {item.id: item.inventory_number for item in instruments}
        current.update({rename.instrument_id: rename.new for rename in report.renames})
        aliases = {row.old_number: (row.instrument_id, current[row.instrument_id], by_id[row.instrument_id].name)
                   for row in history if row.instrument_id in current}
        aliases.update({rename.old: (rename.instrument_id, rename.new, rename.name) for rename in report.renames})
        renamed = {instrument_id: current[instrument_id] for instrument_id, _new, _name in aliases.values()}
        _label_report(session, renamed, report)
        patches = _text_plan(session, aliases, report)
        if not apply:
            session.rollback()
            return report
        now = moscow_now()
        audit = SqlAlchemyAuditRepository(session)
        for rename in report.renames:
            stored = repository.get(rename.instrument_id)
            if stored is None or stored.inventory_number != rename.old:
                raise ValueError(f"Запись {rename.old} изменилась во время перенумерации")
            item = replace(stored, inventory_number=rename.new, version=stored.version + 1)
            repository.save(item)
            record_number_change(session, item.id, rename.old, rename.new, renamed_at=now, actor=ACTOR.name)
            audit.add(AuditEvent(
                id=uuid4(), aggregate_id=item.id, event_type=AUDIT_EVENT, actor=ACTOR, occurred_at=now,
                details={"old": rename.old, "new": rename.new, "category": rename.category,
                         "version": [stored.version, item.version],
                         "message": f"Перенумерация по категории {rename.category}: {rename.old} → {rename.new}"},
            ))
        apply_patches(patches)
        if report.renames:
            _enqueue_etk_refresh(session, now, len(report.renames))
        session.commit()
        return report


def _refuse_alias_clashes(instruments: Sequence[MeasurementInstrument], history: Sequence[InstrumentNumberHistoryRow]) -> None:
    """Прежний номер, совпадающий с живым («си.035» в истории и живой «СИ.035»), делает псевдоним двусмысленным —
    перезапись текста и поиск по номеру не знают, чей он. Такой реестр не перенумеровывается: пары — в отказе."""
    live = {instrument_number_key(item.inventory_number): item.inventory_number for item in instruments}
    clashes = [f"прежний {row.old_number} — живой {live[key]}" for row in history
               if (key := instrument_number_key(row.old_number)) in live]
    if clashes:
        raise ValueError("Прежние номера совпадают с живыми, исправьте вручную: " + "; ".join(sorted(clashes)))


def _enqueue_etk_refresh(session: Session, now: datetime, renamed: int) -> None:
    """Номер записи реестра виден в ЭТК (оборудование операции): перенумерация сама ставит запрос автоматического
    обновления ЭТК — как любая правка справочника, одна ожидающая заявка на причину."""
    pending = session.scalar(select(RefreshRequestRow.id).where(
        RefreshRequestRow.reason == REASON_REFERENCE, RefreshRequestRow.processed_at.is_(None)).limit(1))
    if pending is None and not any(isinstance(item, RefreshRequestRow) and item.reason == REASON_REFERENCE
                                   for item in session.new):
        session.add(RefreshRequestRow(id=uuid4(), reason=REASON_REFERENCE, created_at=now, payload={
            "tables": [ProductionInstrumentRow.__tablename__], "renumbered": renamed}))


def format_report(report: RenumberReport, *, applied: bool = False) -> str:
    lines = ["Изменения записаны." if applied else "Проверка без записи. Для применения добавьте --apply.",
             "ID записи | Было → Стало | Категория | Наименование"]
    lines.extend(f"{item.instrument_id} | {item.old} → {item.new} | {item.category} | {item.name}" for item in report.renames)
    counts = {category.value: sum(item.category == category.value for item in report.renames) for category in InstrumentCategory}
    lines.append(f"Перенумеровать: {len(report.renames)} (" + ", ".join(f"{key} {value}" for key, value in counts.items()) + ")")
    lines.append(f"Строк истории номеров и событий аудита {AUDIT_EVENT}: по {len(report.renames)}")
    lines.append(f"Пропущено (нестандартный номер): {len(report.skipped)}")
    lines.extend(f"Пропущено {item.instrument_id} | {item.number} | {item.category} | {item.name} | {item.reason}"
                 for item in report.skipped)

    def label(item: LabelJob) -> str:
        return f"{item.instrument_id} | этикетка {item.number} → сейчас {item.current} | задание {item.job_id} | {item.status} | {item.queued_at:%d.%m.%Y %H:%M}"

    lines.append(f"Напечатанные этикетки со старым номером (перепечатать): {len(report.reprint)}")
    lines.extend("Перепечатать: " + label(item) for item in report.reprint)
    lines.append(f"Сомнительные задания печати (spooled/unknown/taken/нет задания): {len(report.doubtful)}")
    lines.extend("Проверить: " + label(item) for item in report.doubtful)
    lines.append(f"В очереди со старым номером (напечатаются со старым): {len(report.queued)}")
    lines.extend("В очереди: " + label(item) for item in report.queued)
    lines.append("Живой текст со старыми номерами — " + ("переписан на новые номера:" if applied
                                                          else "будет переписан на новые номера:"))
    lines.append("Таблица | Просмотрено строк | Строк со старыми номерами | Вхождений")
    lines.extend(f"{name} | {counts.scanned} | {counts.changed} | {counts.occurrences}"
                 for name, counts in report.text.tables.items() if counts.changed)
    lines.append(f"Итого строк: {len(report.text_rows)}; вхождений: "
                 f"{sum(counts.occurrences for counts in report.text.tables.values())}")
    lines.extend(f"Текст: {table} | {row_id} | {what}" for table, row_id, what in report.text_rows)
    lines.append(f"Выданных ЭТК со старыми номерами (документ заморожен, новую ревизию выпустит автоматическое "
                 f"обновление ЭТК): {report.text.issued_documents_to_refresh}")
    lines.append(f"Выданных ЭТК без входов генератора (автообновление невозможно, нужна проверка технолога): "
                 f"{len(report.text.issued_documents_without_inputs)}")
    lines.extend(f"Проверить ЭТК {card_id}" for card_id in report.text.issued_documents_without_inputs)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Перенумерация ИО/ВО реестра СИ; по умолчанию без записи")
    parser.add_argument("--apply", action="store_true", help="применить одной транзакцией")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    database_url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not database_url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    try:
        from app.database import build_engine
        engine = build_engine(database_url)
        try:
            report = run(engine, apply=args.apply)
        finally:
            engine.dispose()
    except (ValueError, ConcurrentProductionUpdate) as error:
        print(f"Не выполнено: {error}", file=sys.stderr)
        return 2
    print(format_report(report, applied=args.apply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
