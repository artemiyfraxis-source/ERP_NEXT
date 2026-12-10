"""Уведомление ведёт к делу (обход 08.12.2026, SHELL-10): куда открыть — раздел и параметры адреса.

- `notifications.link` (NULL): адрес экрана без домена в виде `section=intake&q=591К.3` (URL-кодирование), его пишет
  модуль, создавший событие. CHECK `ck_notifications_link`: пусто или начинается с `section=` и не длиннее 500.
- Существующие строки не меняются: `link` у них пуст, и чтение (`app/modules/operations/links.py`) выводит адрес по
  виду и номеру уведомления — так же, как для модулей, которые ссылку ещё не пишут.

Печатает сверку: уведомлений до / после (равны). Откат: столбец и CHECK удаляются. DESTRUCTIVE = False.
"""

import logging
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0262_notification_link"
down_revision: str | None = "0261_fulfillment_remainder_closed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

CHECK_NAME = "ck_notifications_link"
CHECK = "link IS NULL OR (link LIKE 'section=%' AND LENGTH(link) <= 500)"


def _count() -> int:
    return int(op.get_bind().execute(sa.text("SELECT COUNT(*) FROM notifications")).scalar() or 0)


def upgrade() -> None:
    before = _count()
    with op.batch_alter_table("notifications") as batch:
        batch.add_column(sa.Column("link", sa.String(500), nullable=True))
        batch.create_check_constraint(CHECK_NAME, CHECK)
    after = _count()
    logger.info("notifications: до %s, после %s; строки не менялись, ссылка пуста — читается по виду", before, after)
    if before != after:
        raise RuntimeError(f"notifications: было {before}, стало {after}")


def downgrade() -> None:
    with op.batch_alter_table("notifications") as batch:
        batch.drop_constraint(CHECK_NAME, type_="check")
        batch.drop_column("link")
