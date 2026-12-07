"""Архивные заводские номера КБ, отгруженных до номеров (владелец 07.12.2026: «так присвой им номера»).

Заводские номера FRX.<проект>.<изделие>.<k> есть только у изделий заданий (с 14.10.2026). КБ склада готовой продукции,
сданные или отгруженные без изделий заданий, получают по строке на изделие в новой таблице `production_archive_items`:
номер присвоен в ERP задним числом, на изделии не нанесён; заданий, `production_serials` и паспортов не появляется.
Строка на изделие (владелец: «заказы по 350 000 шт ещё будут» — объём держат индексы, а не диапазоны).

Кто получает номера: строка finished_goods с greatest(accepted, sent) > 0, в «шт», с позицией КБ («КБ<n>»), у
которой нет изделия ни в одном неотменённом задании той же КБ (сопоставление КБ и задания — как `kit_stage_key`:
нормализованный проект и позиция задания = КБ или кончается на «.КБ<n>» / «-КБ<n>»). Заказы 35 и 36 — отдельно
(владелец 07.12). Изделий — floor(greatest(accepted, sent)); первые floor(sent) по k — «Отгружено», остальные —
«Сдано на ГП». Первый k — 1 + наибольший занятый k префикса «FRX.<проект>.<изделие>»: по ВСЕМ изделиям заданий
(и отменённых) — по проекту задания и по самому хранимому номеру (переименованный проект хранит старый префикс), по
позициям изделий без k (этикетки по позиции до 0222 могли напечатать) и по уже выданным здесь архивным номерам. После
заполнения миграция проверяет, что ни один архивный номер не совпал с номером изделия задания. КБ, чей
последний номер длиннее 128 знаков, пропускается. Заполнение — одним INSERT … SELECT на КБ по ряду чисел
(PostgreSQL generate_series, SQLite рекурсивный CTE), без цикла по изделиям; сводка печатается.

Существующие строки не меняются; не DESTRUCTIVE. Откат удаляет таблицу.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
import math
import re

from alembic import op
import sqlalchemy as sa

revision: str = "0246_archive_factory_numbers"
down_revision: str | None = "0245_cutting_line_progress"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_archive_items"
REASON = "Отгружено до заводских номеров"
SHIPPED, IN_STOCK = "Отгружено", "Сдано на ГП"
CANCELLED = "Отменено"
FACTORY_NUMBER_LIMIT = 128
UNITS = {"шт", "шт."}
# Owner 07.12.2026: orders 35 and 36 are a separate story — no archive numbers for them (Cyrillic or Latin К).
EXCLUDED_PROJECTS = re.compile(r"^3[56][КK]", re.IGNORECASE)
EXCLUDED_REASON = "заказы 35/36 — отдельно, решение владельца 07.12"

# Frozen copies of app rules (never import app code here): traceability.FACTORY_NUMBER_CHECK's number shape,
# traceability._LOOKALIKE / factory_project / default_designation, shared.project_number.normalize_project_number.
_K = "CAST(item_serial AS VARCHAR(12))"
NUMBER_CHECK = (
    "item_serial >= 1 AND product_designation <> '' AND product_designation NOT LIKE '% %' "
    "AND product_designation NOT LIKE '.%' AND product_designation NOT LIKE '%.' AND factory_number LIKE 'FRX._%' "
    f"AND length(factory_number) > length(product_designation) + length({_K}) + 6 "
    f"AND substr(factory_number, length(factory_number) - length(product_designation) - length({_K}) - 1) "
    f"= '.' || product_designation || '.' || {_K}"
)
_LOOKALIKE = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")
_HOMOGLYPHS = str.maketrans("KCEOPAHTMBXY", "КСЕОРАНТМВХУ")
_KB = re.compile(r"(?:КБ|KB)[\s.\-]*(\d+)", re.IGNORECASE)


def factory_project(project: str) -> str:
    return re.sub(r"\s+", "", str(project or "")).upper().translate(_LOOKALIKE).rstrip(".")


def kb_designation(item_index: str) -> str | None:
    match = _KB.search(re.sub(r"\s+", "", str(item_index or "")).replace("·", "."))
    return f"КБ{int(match.group(1))}" if match else None


def _normalize_project(value: str) -> str:
    normalized = re.sub(r"\s+", "", str(value or "").strip().upper()).translate(_HOMOGLYPHS)
    if re.fullmatch(r"[1-9]\d*(?:К[А-Я]?|МФ)(?:\.[А-Я]{1,3})?\.?", normalized):
        return normalized.rstrip(".") + ".1"
    return normalized


def _same_kb(task_item: str, item_index: str) -> bool:
    """The КБ match of `app.modules.production.plan.kit_stage_key` widened to «<prefix>.КБ<n>» / «<prefix>-КБ<n>»."""
    task, kb = str(task_item or "").strip().upper(), str(item_index or "").strip().upper()
    return bool(kb) and (task == kb or task.endswith(f".{kb}") or task.endswith(f"-{kb}"))


def fill_items(bind, *, good_id, project: str, item_index: str, designation: str, first: int, pieces: int,
               shipped: int, now: datetime) -> None:
    """One set-based INSERT … SELECT of ``pieces`` archive items k = first … first + pieces − 1 of one КБ; the first
    ``shipped`` by k are «Отгружено». The number is factory_number(): 'FRX.' || factory_project || '.' || изделие ||
    '.' || k (the project is normalised once per КБ here: SQLite upper() is ASCII-only)."""
    columns = ("id, finished_good_id, project, item_index, product_designation, item_serial, factory_number, status, "
               "reason, created_at")
    values = ("CAST(:first AS INTEGER) + n - 1, CAST(:prefix AS VARCHAR(128)) || "
              "CAST(CAST(:first AS INTEGER) + n - 1 AS VARCHAR(12)), "
              f"CASE WHEN n <= CAST(:shipped AS INTEGER) THEN '{SHIPPED}' ELSE '{IN_STOCK}' END, :reason, :now")
    if bind.dialect.name == "postgresql":
        sql = (f"INSERT INTO {TABLE} ({columns}) SELECT gen_random_uuid(), :good, :project, :item_index, "
               f":designation, {values} FROM generate_series(1, CAST(:pieces AS INTEGER)) AS series(n)")
    else:
        sql = ("WITH RECURSIVE series(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM series "
               "WHERE n < CAST(:pieces AS INTEGER)) "
               f"INSERT INTO {TABLE} ({columns}) SELECT lower(hex(randomblob(16))), :good, :project, :item_index, "
               f":designation, {values} FROM series")
    statement = sa.text(sql).bindparams(sa.bindparam("good", type_=sa.Uuid()),
                                        sa.bindparam("now", type_=sa.DateTime(timezone=True)))
    bind.execute(statement, {
        "good": good_id, "project": project, "item_index": item_index, "designation": designation,
        "first": first, "prefix": f"FRX.{factory_project(project)}.{designation}.", "shipped": shipped,
        "pieces": pieces, "reason": REASON, "now": now,
    })


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("finished_good_id", sa.Uuid(), sa.ForeignKey("finished_goods.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("project", sa.String(255), nullable=False),
        sa.Column("item_index", sa.String(255), nullable=False),
        sa.Column("product_designation", sa.String(64), nullable=False),
        sa.Column("item_serial", sa.Integer(), nullable=False),
        sa.Column("factory_number", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("factory_number", name="ux_archive_item_factory_number"),
        sa.UniqueConstraint("project", "product_designation", "item_serial", name="ux_archive_item_serial"),
        sa.CheckConstraint(NUMBER_CHECK, name="ck_archive_item_factory_number"),
        sa.CheckConstraint("status IN ('Сдано на ГП', 'Отгружено')", name="ck_archive_item_status"),
        sa.CheckConstraint("reason = 'Отгружено до заводских номеров'", name="ck_archive_item_reason"),
    )
    op.create_index("ix_archive_item_good_serial", TABLE, ["finished_good_id", "item_serial"])
    _fill(op.get_bind())


def _fill(bind) -> None:
    goods_table = sa.table("finished_goods", sa.column("id", sa.Uuid()), sa.column("project", sa.String()),
                           sa.column("item_index", sa.String()), sa.column("unit", sa.String()),
                           sa.column("accepted", sa.Numeric(18, 6)), sa.column("sent", sa.Numeric(18, 6)))
    tasks_table = sa.table("production_tasks", sa.column("id", sa.Uuid()), sa.column("project", sa.String()),
                           sa.column("item", sa.String()), sa.column("status", sa.String()))
    serials_table = sa.table("production_serials", sa.column("task_id", sa.Uuid()), sa.column("position", sa.Integer()),
                             sa.column("item_serial", sa.Integer()), sa.column("product_designation", sa.String()),
                             sa.column("factory_number", sa.String()))
    tasks = {row.id: row for row in bind.execute(sa.select(tasks_table))}
    live: dict[str, list[str]] = {}
    live_kb: set[tuple[str, str]] = set()
    # The last k already taken per number prefix «FRX.<проект>.<изделие>» (upper case), from three sources:
    # (a) the stored number itself — a renamed project keeps its old prefix (prod 07.12: 830К. holds FRX.831К.…);
    # (b) the task's current project and the item's designation;
    # (c) positions of items without k (labels printed by position before 0222, e.g. cancelled 708К. tasks) —
    #     an archive number never repeats a number that may already be printed on a physical label.
    last_k: dict[str, int] = {}

    def take(prefix: str, k: int) -> None:
        key = prefix.upper()
        last_k[key] = max(last_k.get(key, 0), int(k))

    for task_id, position, k, designation, number in bind.execute(sa.select(
            serials_table.c.task_id, serials_table.c.position, serials_table.c.item_serial,
            serials_table.c.product_designation, serials_table.c.factory_number)):
        task = tasks.get(task_id)
        if task is None:
            continue
        if task.status != CANCELLED:
            live.setdefault(_normalize_project(task.project), []).append(task.item)
            if (kb := kb_designation(task.item)) is not None:
                live_kb.add((_normalize_project(task.project), kb))
        if k is not None:
            take(f"FRX.{factory_project(task.project)}.{designation}", k)
            if number and number.endswith(f".{k}"):
                take(number[:-len(f".{k}")], k)
        elif (kb := kb_designation(task.item)) is not None:
            take(f"FRX.{factory_project(task.project)}.{kb}", position)

    now = datetime.now(UTC)
    skipped: Counter[str] = Counter()
    numbered, by_status = 0, Counter()
    goods = sorted(bind.execute(sa.select(goods_table)), key=lambda row: (row.project, row.item_index, str(row.id)))
    for good in goods:
        accepted, sent = Decimal(good.accepted or 0), Decimal(good.sent or 0)
        quantity = max(accepted, sent)
        if quantity <= 0:
            continue
        label = f"{good.project} {good.item_index}"
        designation = kb_designation(good.item_index)
        reason = None
        if EXCLUDED_PROJECTS.match(re.sub(r"\s+", "", good.project or "")):
            reason = EXCLUDED_REASON
        elif str(good.unit or "").strip().lower() not in UNITS:
            reason = f"единица «{good.unit}», не «шт»"
        elif math.floor(quantity) < 1:
            reason = "меньше 1 шт"
        elif designation is None:
            reason = "позиция не КБ"
        elif not factory_project(good.project):
            reason = "нет проекта"
        elif (_normalize_project(good.project), designation) in live_kb or any(
                _same_kb(item, good.item_index) for item in live.get(_normalize_project(good.project), ())):
            skipped["есть изделия неотменённых заданий"] += 1
            continue
        pieces = math.floor(quantity)
        if reason is None:
            key = f"FRX.{factory_project(good.project)}.{designation}".upper()
            first = last_k.get(key, 0) + 1
            last = first + pieces - 1
            if len(f"FRX.{factory_project(good.project)}.{designation}.{last}") > FACTORY_NUMBER_LIMIT:
                reason = f"номер длиннее {FACTORY_NUMBER_LIMIT} знаков"
        if reason is not None:
            skipped[reason] += 1
            print(f"0246_archive_factory_numbers: пропущена КБ {label} ({quantity.normalize():f} {good.unit}) — {reason}")
            continue
        shipped = min(math.floor(sent), pieces)
        fill_items(bind, good_id=good.id, project=good.project, item_index=good.item_index, designation=designation,
                   first=first, pieces=pieces, shipped=shipped, now=now)
        last_k[key] = last
        numbered += 1
        by_status[SHIPPED] += shipped
        by_status[IN_STOCK] += pieces - shipped
    rows = bind.execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    if rows != by_status[SHIPPED] + by_status[IN_STOCK]:
        raise RuntimeError(f"{TABLE}: записано {rows} изделий, ожидалось {sum(by_status.values())}")
    # No constraint spans two tables: prove here that no archive number repeats an item number of a task.
    clashes = bind.execute(sa.text(
        f"SELECT count(*) FROM {TABLE} a JOIN production_serials s ON s.factory_number = a.factory_number")).scalar_one()
    if clashes:
        raise RuntimeError(f"{TABLE}: {clashes} архивных номеров совпали с номерами изделий заданий")
    print(f"0246_archive_factory_numbers: КБ с номерами {numbered}, изделий {rows} "
          f"(«{SHIPPED}» {by_status[SHIPPED]}, «{IN_STOCK}» {by_status[IN_STOCK]}); пропущено КБ: "
          + (", ".join(f"{name} — {count}" for name, count in sorted(skipped.items())) or "нет"))


def downgrade() -> None:
    op.drop_index("ix_archive_item_good_serial", table_name=TABLE)
    op.drop_table(TABLE)
