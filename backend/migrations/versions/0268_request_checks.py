"""Заявки: цены не отрицательные, план. дата не раньше срока закупки — ограничения в базе (проход 21.12.2026, RQ-16).

Сервер принимал заявку с ценой −5 и с план. датой раньше срока закупки. Теперь их отклоняют проверки новых заявок
(`requests/checks.py`), а база держит то же для новых строк:
- `ck_requests_price_not_negative` — `price IS NULL OR price >= 0`;
- `ck_requests_price_with_vat_not_negative` — `price_with_vat IS NULL OR price_with_vat >= 0`;
- `ck_requests_planned_not_before_deadline` — `planned_date >= procurement_deadline`.

Старые строки, которые этому не отвечают, остаются как есть и по-прежнему открываются, передаются в закупку и
двигаются по статусам: новая колонка `legacy_unchecked` (NOT NULL, по умолчанию FALSE) ставится в TRUE только таким
строкам, и каждое ограничение начинается с `legacy_unchecked OR …`. Поэтому все три ограничения проверены (VALID,
без NOT VALID) на всех строках, а PostgreSQL, перепроверяющий строку при её обновлении, не мешает передать старую
заявку в закупку. Новые строки получают FALSE и проверяются полностью. Снимается отметка только приложением, когда
отмеченная строка приведена в порядок (`SqlAlchemyRequestRepository.add`: цены ≥ 0 и план. дата ≥ срока — флаг FALSE, и
ограничения снова её защищают). Пути правки цен и дат заявки на 21.12.2026 нет (окно заявки с правкой — lane L21), так
что сейчас отметка не снимается никогда; правка, которая появится, снимет её этим же кодом.

Данные заявок не меняются, кроме этой отметки. Печатает сверку: строк до / после (равны), сколько отмечено и по
какой причине. DESTRUCTIVE = False. Откат снимает ограничения и колонку.
"""

import logging

from alembic import op
import sqlalchemy as sa

revision = "0268_request_checks"
down_revision = "0267_document_print_duplex"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "requests"
FLAG = "legacy_unchecked"
RULES = {
    "ck_requests_price_not_negative": "price IS NULL OR price >= 0",
    "ck_requests_price_with_vat_not_negative": "price_with_vat IS NULL OR price_with_vat >= 0",
    "ck_requests_planned_not_before_deadline": "planned_date >= procurement_deadline",
}


def _count(bind, where: str = "1 = 1") -> int:
    return int(bind.execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE {where}")).scalar() or 0)


def upgrade() -> None:
    bind = op.get_bind()
    before = _count(bind)
    violating = {name: _count(bind, f"NOT ({rule})") for name, rule in RULES.items()}
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column(FLAG, sa.Boolean(), nullable=False, server_default=sa.false()))
    any_rule = " OR ".join(f"NOT ({rule})" for rule in RULES.values())
    bind.execute(sa.text(f"UPDATE {TABLE} SET {FLAG} = TRUE WHERE {any_rule}"))
    with op.batch_alter_table(TABLE) as batch:
        for name, rule in RULES.items():
            batch.create_check_constraint(name, f"{FLAG} OR ({rule})")
    after = _count(bind)
    flagged = _count(bind, FLAG)
    logger.info(
        "0268 %s: до %s, после %s; отмечено старых строк %s (%s)", TABLE, before, after, flagged,
        ", ".join(f"{name}: {count}" for name, count in violating.items()),
    )
    if before != after or flagged > before or flagged < max(violating.values(), default=0):
        raise RuntimeError(f"0268: строки изменились: {before} → {after}, отмечено {flagged}, нарушений {violating}")


def downgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        for name in reversed(list(RULES)):
            batch.drop_constraint(name, type_="check")
        batch.drop_column(FLAG)
