"""Закрытие задания: когда, кто и на каком основании оно стало «Выполнено» (владелец 03.12.2026: ПЗ-0022 показывает
«опоздание 42 дн», хотя изделия давно отгружены — задание закрывается и по отгрузке, а «План и факт» берёт момент
закрытия из задания, а не «сейчас»).

`production_tasks`: `finished_at` (момент), `finished_by` (кто закрыл), `finish_basis` — `stages` (финальный этап сдал
тираж, «Отметить «Выполнено»»), `delivery` (площадка сдала весь тираж) или `shipment` (изделия отгружены заказчику).
CHECK: у задания «Выполнено» есть все три (автор не пустой), у любого другого статуса — ни одного; основание — из трёх.

Уже выполненные задания (на проде их нет; демо и тестовые базы) получают момент и автора из последнего события
«Выполнено» / «Сдано» журнала действий, без события — момент создания и «ERP (миграция 0239)»; основание — сдача у
отданного площадке, иначе этапы. Остальные строки не меняются; не DESTRUCTIVE. Откат снимает колонки: момент и автор
закрытия остаются в журнале действий (production.done / production.delivered).
"""

from alembic import op
import sqlalchemy as sa

revision = "0239_production_task_finish"
down_revision = "0236_batch_passport_documents"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_tasks"
FINISHED = "ck_production_tasks_finished"
BASIS = "ck_production_tasks_finish_basis"
DONE = "Выполнено"
# Frozen copy of the app rule (infrastructure.py TASK_FINISHED_CHECK / TASK_FINISH_BASIS_CHECK): never import app code.
FINISHED_SQL = (
    "(status = 'Выполнено' AND finished_at IS NOT NULL AND finished_by IS NOT NULL AND finished_by <> '' "
    "AND finish_basis IS NOT NULL) "
    "OR (status <> 'Выполнено' AND finished_at IS NULL AND finished_by IS NULL AND finish_basis IS NULL)"
)
BASIS_SQL = "finish_basis IS NULL OR finish_basis IN ('stages', 'delivery', 'shipment')"
CLOSING_EVENTS = "('production.done', 'production.delivered')"
LAST_EVENT = (
    "FROM audit_events WHERE audit_events.aggregate_id = production_tasks.id "
    f"AND audit_events.event_type IN {CLOSING_EVENTS} ORDER BY audit_events.occurred_at DESC LIMIT 1"
)


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("finished_by", sa.String(255), nullable=True))
        batch.add_column(sa.Column("finish_basis", sa.String(16), nullable=True))
    op.get_bind().execute(sa.text(
        f"UPDATE {TABLE} SET "
        f"finished_at = COALESCE((SELECT audit_events.occurred_at {LAST_EVENT}), created_at), "
        f"finished_by = COALESCE((SELECT NULLIF(audit_events.actor_name, '') {LAST_EVENT}), 'ERP (миграция 0239)'), "
        "finish_basis = CASE WHEN handed_to <> '' THEN 'delivery' ELSE 'stages' END "
        "WHERE status = :done"
    ), {"done": DONE})
    with op.batch_alter_table(TABLE) as batch:
        batch.create_check_constraint(FINISHED, FINISHED_SQL)
        batch.create_check_constraint(BASIS, BASIS_SQL)


def downgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(BASIS, type_="check")
        batch.drop_constraint(FINISHED, type_="check")
        batch.drop_column("finish_basis")
        batch.drop_column("finished_by")
        batch.drop_column("finished_at")
