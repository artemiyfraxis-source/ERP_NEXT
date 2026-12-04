"""Замер КСВН сборки без «на границе» (владелец 04.12.2026: «я хочу убрать понятие на границе»): решает один замер.

СТО ФРАК-002-2026 п. 13.3 (изм. 04.12.2026): наибольший КСВН ≤ норма + U — годно, выше — брак, сразу по первому замеру,
без перемера и решения контролёра. Прежнее ограничение `ck_production_vswr_auto_verdict` пускало «годно» выше нормы
только у перемера (repeat_of IS NOT NULL); теперь и у первого замера — при известной U ВАЦ и не выше нормы + U.

Ограничение только расширяется: строки не меняются, каждая существующая ему удовлетворяет («на границе» и правило
повтора у старых строк остаются допустимыми). DESTRUCTIVE = False. Откат возвращает прежнее ограничение и отказывает,
если уже есть первые замеры «годно» выше нормы (их решение прежнее ограничение не выражает).
"""

from alembic import op
import sqlalchemy as sa

revision: str = "0243_vswr_one_measurement"
down_revision: str | None = "0242_techcard_partner_projects"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_vswr_measurements"
NAME = "ck_production_vswr_auto_verdict"
OLD_AUTO = (
    "verdict_manual OR (complete IS FALSE AND verdict = 'fail') OR (norm_vswr_max IS NOT NULL AND ("
    "(repeat_of IS NULL AND ((verdict = 'pass' AND max_vswr <= norm_vswr_max)"
    " OR (verdict = 'fail' AND max_vswr > norm_vswr_max)"
    " OR (verdict = 'border' AND uncertainty IS NOT NULL AND abs(max_vswr - norm_vswr_max) <= uncertainty + 0.000001)))"
    " OR (repeat_of IS NOT NULL AND uncertainty IS NOT NULL AND ((verdict = 'fail' AND max_vswr > norm_vswr_max + uncertainty - 0.000001)"
    " OR ((verdict = 'pass' OR verdict = 'border') AND max_vswr <= norm_vswr_max + uncertainty + 0.000001)))))"
)
NEW_AUTO = (
    "verdict_manual OR (complete IS FALSE AND verdict = 'fail') OR (norm_vswr_max IS NOT NULL AND ("
    "(repeat_of IS NULL AND ((verdict = 'pass' AND (max_vswr <= norm_vswr_max"
    " OR (uncertainty IS NOT NULL AND max_vswr <= norm_vswr_max + uncertainty + 0.000001)))"
    " OR (verdict = 'fail' AND max_vswr > norm_vswr_max)"
    " OR (verdict = 'border' AND uncertainty IS NOT NULL AND abs(max_vswr - norm_vswr_max) <= uncertainty + 0.000001)))"
    " OR (repeat_of IS NOT NULL AND uncertainty IS NOT NULL AND ((verdict = 'fail' AND max_vswr > norm_vswr_max + uncertainty - 0.000001)"
    " OR ((verdict = 'pass' OR verdict = 'border') AND max_vswr <= norm_vswr_max + uncertainty + 0.000001)))))"
)


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(NAME, type_="check")
        batch.create_check_constraint(NAME, NEW_AUTO)


def downgrade() -> None:
    blocking = op.get_bind().execute(sa.text(
        f"SELECT count(*) FROM {TABLE} WHERE NOT verdict_manual AND repeat_of IS NULL AND verdict = 'pass'"
        " AND norm_vswr_max IS NOT NULL AND max_vswr > norm_vswr_max")).scalar()
    if blocking:
        raise RuntimeError(f"{blocking} VSWR attempts passed above the norm within U by one measurement — "
                           "downgrade would lose their decision")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(NAME, type_="check")
        batch.create_check_constraint(NAME, OLD_AUTO)
