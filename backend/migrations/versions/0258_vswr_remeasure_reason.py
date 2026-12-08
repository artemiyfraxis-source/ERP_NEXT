"""Причина повторного измерения КСВН сборки (СТО ФРАК-002-2026 п. 12.4.1: «причину повторного измерения фиксируют в ERP»).

`production_vswr_measurements.remeasure_reason` — причина «Измерить заново» (неправильное подключение ИУ: момент затяжки,
загрязнение соединителей, не тот переход…), записанная вместе с замером. Два ограничения:

- `ck_production_vswr_remeasure_reason_text` — пусто (NULL) или 1–500 знаков без пробелов по краям; ему удовлетворяет
  каждая строка (столбец новый), проверяется сразу;
- `ck_production_vswr_remeasure_reason` — повторная попытка изделия (attempt > 1), которая не решение контролёра
  (verdict_manual) и не перемер старой серии «на границе» (repeat_of), несёт причину. Строки до этой миграции причины не
  имеют и не получают (причины не придумываются): в PostgreSQL ограничение добавляется NOT VALID — оно действует для
  новых и изменённых строк, старые остаются как записаны; в SQLite (тесты, превью) — пересборкой таблицы без проверки
  старых строк, как 0166.

SQLite хранит старые строки, нарушающие второе ограничение: следующая пересборка этой таблицы (batch_alter_table с
recreate) должна идти с `PRAGMA ignore_check_constraints = ON`, как здесь и в 0107/0110/0115, иначе копирование строк
упадёт. PostgreSQL этого не требует (NOT VALID не перепроверяется при ALTER).

Строки не меняются. DESTRUCTIVE = False. Откат удаляет столбец и ограничения; если причины уже записаны — отказ (откат
их потеряет).
"""

from alembic import op
import sqlalchemy as sa

revision: str = "0258_vswr_remeasure_reason"
down_revision: str | None = "0256_dia_records"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_vswr_measurements"
COLUMN = "remeasure_reason"
TEXT_CHECK = "ck_production_vswr_remeasure_reason_text"
TEXT_SQL = "remeasure_reason IS NULL OR (length(trim(remeasure_reason)) BETWEEN 1 AND 500 AND remeasure_reason = trim(remeasure_reason))"
REQUIRED_CHECK = "ck_production_vswr_remeasure_reason"
REQUIRED_SQL = ("attempt = 1 OR verdict_manual OR repeat_of IS NOT NULL"
                " OR (remeasure_reason IS NOT NULL AND length(trim(remeasure_reason)) > 0)")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))
        op.create_check_constraint(TEXT_CHECK, TABLE, TEXT_SQL)
        op.execute(sa.text(f"ALTER TABLE {TABLE} ADD CONSTRAINT {REQUIRED_CHECK} CHECK ({REQUIRED_SQL}) NOT VALID"))
        return
    # SQLite: the table is rebuilt; earlier re-measures without a reason are copied as they are.
    op.execute(sa.text("PRAGMA ignore_check_constraints = ON"))
    try:
        with op.batch_alter_table(TABLE, recreate="always") as batch:
            batch.add_column(sa.Column(COLUMN, sa.Text(), nullable=True))
            batch.create_check_constraint(TEXT_CHECK, TEXT_SQL)
            batch.create_check_constraint(REQUIRED_CHECK, REQUIRED_SQL)
    finally:
        op.execute(sa.text("PRAGMA ignore_check_constraints = OFF"))


def downgrade() -> None:
    bind = op.get_bind()
    stored = bind.execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE {COLUMN} IS NOT NULL")).scalar()
    if stored:
        raise RuntimeError(f"{stored} VSWR re-measures carry their reason (СТО ФРАК-002 п. 12.4.1) — downgrade would lose it")
    if bind.dialect.name == "postgresql":
        op.drop_constraint(REQUIRED_CHECK, TABLE, type_="check")
        op.drop_constraint(TEXT_CHECK, TABLE, type_="check")
        op.drop_column(TABLE, COLUMN)
        return
    op.execute(sa.text("PRAGMA ignore_check_constraints = ON"))
    try:
        with op.batch_alter_table(TABLE, recreate="always") as batch:
            batch.drop_constraint(REQUIRED_CHECK, type_="check")
            batch.drop_constraint(TEXT_CHECK, type_="check")
            batch.drop_column(COLUMN)
    finally:
        op.execute(sa.text("PRAGMA ignore_check_constraints = OFF"))
