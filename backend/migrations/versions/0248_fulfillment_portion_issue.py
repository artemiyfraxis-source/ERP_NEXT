"""Комплектация: выдача КБ частями «выдать на N шт» (владелец 07.12.2026).

Schema plus a backfill of one new column (the production database is live):
- `fulfillment_requests.kb_quantity` (nullable) — how many pieces the КБ is (its kitset run); a main kit is issued in
  portions by it. NULL — a manual request, a «Довыдача», or a kit past picking: issued whole, as before.
- `fulfillment_requests.pieces_issued` / `pieces_waived` (NOT NULL DEFAULT 0) — pieces handed out, pieces an
  over-report confirmation took off the КБ.
- request CHECKs: КБ quantity ≥ 1; pieces only with a КБ quantity and issued ≤ it; КБ quantity only on a main kit;
  «Выдана частично» is some but not all pieces out.
- line CHECKs: quantities ≥ 0; a line holds reserve or issue, never both; reserve + issue ≤ need; a return settles no
  more than was issued. Lines that already break one of them stop the migration BEFORE anything changes, named by
  request number and position — nothing is fixed silently; the storekeeper/owner fixes them and the update runs again.

Backfill: a main kit with project + КБ in «Новая», «Недоукомплектован», «Укомплектован» or «Готов к выдаче» takes the run
of its КБ from the project's kitset (`techcard_kitsets`, matched by the project key, assembly by its КБ) when that run
is a whole number ≥ 1. No kitset, no such assembly, a duplicated assembly, a run of 0 or a fractional run → NULL and a
line in the migration log (request number + reason). Kits already issued, returned, closed or cancelled stay NULL.

The normalization below is a frozen copy of the app's functions as of this revision (a migration must not change when
the app code does).

Downgrade refuses while a kit is «Выдана частично» or an over-report was confirmed (`pieces_waived` > 0) — those rows
can't be told by the older schema; otherwise it drops the checks and the three columns. DESTRUCTIVE = False.
"""

from decimal import Decimal, InvalidOperation
import json
import logging
import re
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0248_fulfillment_portion_issue"
down_revision: str | None = "0246_archive_factory_numbers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

PARTLY = "Выдана частично"
CANCELLED = "Отменена"
OPEN = ("Новая", "Недоукомплектован", "Укомплектован", "Готов к выдаче")
LIVE_KIT_WHERE = f"kind = 'main' AND status <> '{CANCELLED}' AND project_key IS NOT NULL AND item_index IS NOT NULL"

REQUEST_CHECKS = (
    ("ck_fulfillment_requests_kb_quantity", "kb_quantity IS NULL OR kb_quantity >= 1"),
    ("ck_fulfillment_requests_pieces",
     "pieces_issued >= 0 AND pieces_waived >= 0 AND (kb_quantity IS NOT NULL OR (pieces_issued = 0 AND pieces_waived = 0))"
     " AND (kb_quantity IS NULL OR pieces_issued <= kb_quantity)"),
    ("ck_fulfillment_requests_kb_main", "kind = 'main' OR kb_quantity IS NULL"),
    ("ck_fulfillment_requests_partly",
     f"status <> '{PARTLY}' OR (pieces_issued > 0 AND pieces_issued < kb_quantity)"),
)
LINE_CHECKS = (
    ("ck_fulfillment_lines_nonneg", "requirement >= 0 AND reserved >= 0 AND issued >= 0"),
    ("ck_fulfillment_lines_one_side", "reserved = 0 OR issued = 0"),
    ("ck_fulfillment_lines_within", "reserved + issued <= requirement"),
    ("ck_fulfillment_lines_settled", "returned_good + defective_returned + defective_missing <= issued"),
)
_SHOWN_VIOLATORS = 20

_KB = re.compile(r"КБ\s*-?\s*(\d+)", re.IGNORECASE)
_PROJECT_HOMOGLYPHS = str.maketrans("KCEOPAHTMBXY", "КСЕОРАНТМВХУ")
_PROJECT_WITHOUT_VERSION = re.compile(r"([1-9]\d*(?:К[А-Я]?|МФ)(?:\.[А-Я]{1,3})?)\.?")


def _project_key(value: str | None) -> str:
    """procurement.domain.project_key as of this revision (fulfillment_requests.project_key is written with it)."""
    normalized = re.sub(r"\s+", "", str(value or "").strip().upper()).translate(_PROJECT_HOMOGLYPHS)
    match = _PROJECT_WITHOUT_VERSION.fullmatch(normalized)
    return f"{match.group(1)}.1" if match else normalized.rstrip(".")


def _item_index_key(value: str | None) -> str:
    """fulfillment.domain.item_index_key as of this revision: «кб 1», «КБ-1», «КБ1» → «КБ1»."""
    match = _KB.search(str(value or ""))
    return f"КБ{int(match.group(1))}" if match else re.sub(r"[\s\-]+", "", str(value or "")).upper()


def _whole_run(value: object) -> int | None:
    try:
        run = Decimal(str(value if value is not None else ""))
    except InvalidOperation:
        return None
    if not run.is_finite() or run < 1 or run != run.to_integral_value():
        return None
    return int(run)


def _refuse_line_violators(connection) -> None:
    condition = " AND ".join(f"({check})" for _, check in LINE_CHECKS)
    rows = connection.execute(sa.text(
        "SELECT r.number, l.name, l.requirement, l.reserved, l.issued, l.returned_good, l.defective_returned,"
        " l.defective_missing FROM fulfillment_lines l JOIN fulfillment_requests r ON r.id = l.request_id"
        f" WHERE NOT ({condition}) ORDER BY r.number, l.position"
    )).fetchall()
    if not rows:
        return
    shown = "; ".join(
        f"{row[0]} «{row[1]}»: потребность {row[2]}, резерв {row[3]}, выдано {row[4]}, возврат {row[5]}/{row[6]}/{row[7]}"
        for row in rows[:_SHOWN_VIOLATORS]
    )
    more = f" и ещё {len(rows) - _SHOWN_VIOLATORS}" if len(rows) > _SHOWN_VIOLATORS else ""
    raise RuntimeError(
        "Миграция 0248 остановлена, база не изменена: строки комплектации нарушают новые проверки "
        f"(строк: {len(rows)}) — {shown}{more}. Исправьте их и повторите обновление."
    )


def _backfill(connection) -> None:
    kitsets: dict[str, list[list]] = {}
    for project, assemblies in connection.execute(sa.text("SELECT project, assemblies FROM techcard_kitsets")):
        parsed = json.loads(assemblies) if isinstance(assemblies, str) else assemblies
        kitsets.setdefault(_project_key(project), []).append(parsed if isinstance(parsed, list) else [])
    placeholders = ", ".join(f":s{index}" for index in range(len(OPEN)))
    rows = connection.execute(sa.text(
        "SELECT id, number, project_key, item_index FROM fulfillment_requests WHERE kind = 'main'"
        " AND project_key IS NOT NULL AND item_index IS NOT NULL"
        f" AND status IN ({placeholders}) ORDER BY number"
    ), {f"s{index}": status for index, status in enumerate(OPEN)}).fetchall()
    update = sa.text("UPDATE fulfillment_requests SET kb_quantity = :kb WHERE id = :id")
    filled = 0
    for request_id, number, project, kb in rows:
        found = kitsets.get(project, [])
        if not found:
            logger.warning("0248: %s — КБ quantity left empty: no kitset of project %s", number, project)
            continue
        if len(found) > 1:
            logger.warning("0248: %s — КБ quantity left empty: %d kitsets of project %s", number, len(found), project)
            continue
        runs = [item.get("run") for item in found[0] if isinstance(item, dict) and _item_index_key(item.get("index")) == kb]
        if len(runs) != 1:
            reason = "no assembly" if not runs else f"{len(runs)} assemblies"
            logger.warning("0248: %s — КБ quantity left empty: %s %s in the kitset of %s", number, reason, kb, project)
            continue
        quantity = _whole_run(runs[0])
        if quantity is None:
            logger.warning("0248: %s — КБ quantity left empty: run %r of %s is not a whole number ≥ 1", number, runs[0], kb)
            continue
        connection.execute(update, {"kb": quantity, "id": request_id})
        filled += 1
    logger.info("0248: КБ quantity set on %d of %d open main kits", filled, len(rows))


def upgrade() -> None:
    connection = op.get_bind()
    _refuse_line_violators(connection)
    # SQLite rebuilds the table in batch mode and would lose the partial UNIQUE index: drop it, put it back after.
    op.drop_index("uq_fulfillment_requests_live_kit", table_name="fulfillment_requests")
    with op.batch_alter_table("fulfillment_requests") as batch:
        batch.add_column(sa.Column("kb_quantity", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("pieces_issued", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("pieces_waived", sa.Integer(), nullable=False, server_default="0"))
        for name, check in REQUEST_CHECKS:
            batch.create_check_constraint(name, check)
    op.create_index(
        "uq_fulfillment_requests_live_kit", "fulfillment_requests", ["project_key", "item_index"], unique=True,
        postgresql_where=sa.text(LIVE_KIT_WHERE), sqlite_where=sa.text(LIVE_KIT_WHERE),
    )
    _backfill(connection)
    with op.batch_alter_table("fulfillment_lines") as batch:
        for name, check in LINE_CHECKS:
            batch.create_check_constraint(name, check)


def downgrade() -> None:
    connection = op.get_bind()
    blocked = connection.execute(sa.text(
        "SELECT number FROM fulfillment_requests WHERE status = :partly OR pieces_waived > 0 ORDER BY number"
    ), {"partly": PARTLY}).scalars().all()
    if blocked:
        raise RuntimeError(
            "Откат 0248 невозможен: заявки выданы частично или с подтверждённым перевыпуском — "
            f"{', '.join(blocked[:_SHOWN_VIOLATORS])}. Восстановите копию базы до обновления."
        )
    with op.batch_alter_table("fulfillment_lines") as batch:
        for name, _ in reversed(LINE_CHECKS):
            batch.drop_constraint(name, type_="check")
    op.drop_index("uq_fulfillment_requests_live_kit", table_name="fulfillment_requests")
    with op.batch_alter_table("fulfillment_requests") as batch:
        for name, _ in reversed(REQUEST_CHECKS):
            batch.drop_constraint(name, type_="check")
        batch.drop_column("pieces_waived")
        batch.drop_column("pieces_issued")
        batch.drop_column("kb_quantity")
    op.create_index(
        "uq_fulfillment_requests_live_kit", "fulfillment_requests", ["project_key", "item_index"], unique=True,
        postgresql_where=sa.text(LIVE_KIT_WHERE), sqlite_where=sa.text(LIVE_KIT_WHERE),
    )
