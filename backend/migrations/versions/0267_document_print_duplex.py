"""Двусторонняя печать обычных документов (владелец 17.12.2026: «двухсторонняя печать епт»).

`warehouse_document_print_jobs.duplex` — печатать ли задание с двух сторон (переворот по длинной стороне). Раньше
двусторонними уходили только паспорта ОТК (`source = 'passport'`); у загруженного файла выбора не было. Агент уже
слушается `duplex` из задания, поэтому его менять не надо.

Прежние задания остаются такими, какими печатались: колонка добавляется с DEFAULT FALSE, и только у паспортов
становится TRUE. Новое ограничение `ck_document_print_job_passport_duplex` (`source <> 'passport' OR duplex`) делает
паспорт не двусторонним невозможным. Печатает сверку: строк до / после (равны) и сколько двусторонних.
DESTRUCTIVE = False. Откат убирает ограничение и колонку.
"""

import logging

from alembic import op
import sqlalchemy as sa

revision = "0267_document_print_duplex"
down_revision = "0266_grn_old_category"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

JOBS = "warehouse_document_print_jobs"
PASSPORT_DUPLEX = "ck_document_print_job_passport_duplex"


def _count(bind, where: str = "TRUE") -> int:
    return int(bind.execute(sa.text(f"SELECT count(*) FROM {JOBS} WHERE {where}")).scalar() or 0)


def upgrade() -> None:
    bind = op.get_bind()
    before = _count(bind)
    passports = _count(bind, "source = 'passport'")
    with op.batch_alter_table(JOBS) as batch:
        batch.add_column(sa.Column("duplex", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Паспорт всегда печатался двусторонним — прежние строки говорят об этом же.
    bind.execute(sa.text(f"UPDATE {JOBS} SET duplex = TRUE WHERE source = 'passport'"))
    with op.batch_alter_table(JOBS) as batch:
        batch.create_check_constraint(PASSPORT_DUPLEX, "source <> 'passport' OR duplex")
    after = _count(bind)
    duplex = _count(bind, "duplex")
    logger.info("0267 %s: до %s, после %s; паспортов %s, двусторонних %s", JOBS, before, after, passports, duplex)
    if before != after or duplex != passports:
        raise RuntimeError(f"0267: строки изменились: {before} → {after}, двусторонних {duplex} при паспортах {passports}")


def downgrade() -> None:
    with op.batch_alter_table(JOBS) as batch:
        batch.drop_constraint(PASSPORT_DUPLEX, type_="check")
        batch.drop_column("duplex")
