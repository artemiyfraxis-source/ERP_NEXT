"""ОТК по изделиям (владелец 27.11.2026, план ОТК v2 §1, §4): попытка ОТК изделия и строки её чек-листа.

`production_qc_reviews` — одна попытка ОТК одного изделия (`production_serials`): открыта → «годен» / «на доработку» /
«брак»; брак решает «Ресурсное планирование» (Доработка / Списание / Использовать как есть, акт). Когда все изделия
коробки финальной операции получили окончательное решение, коробка принимается ОТК по-старому
(`production_qc_inspections`), и попытка запоминает её (`box_id`). Попытка не правится задним числом: версия, решение ⇒
контролёр и время, доработка ⇒ причина, брак ⇒ номер, характер и описание, решение по браку ⇒ кто, когда и акт; одна
открытая попытка на изделие (частичный UNIQUE), номер попытки на изделие уникален.

`production_qc_review_checks` — строки чек-листа попытки: критерий и основание копируются из ЭТК (поменяли ЭТК —
история не меняется), результат «годно»/«не годно» ⇒ кто и когда; замер КСВН — только у строки КСВН.

`production_serials.status` получает «На доработке» и CHECK на список статусов (до этой ревизии CHECK не было;
код пишет только эти пять слов, иначе апгрейд отказывает с перечнем). Не DESTRUCTIVE: данные не меняются.

Откат отказывает (до изменения схемы), пока есть попытки ОТК или изделия «На доработке»: это решения ОТК по номерам.
"""

from alembic import op
import sqlalchemy as sa

revision = "0223_production_qc_reviews"
down_revision = "0222_production_serial_factory_number"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

SERIALS = "production_serials"
SERIAL_STATUS = "ck_production_serial_status"
# Frozen copies of the app rules (infrastructure.py): never import app code here.
STATUSES = ("В работе", "Принято ОТК", "Сдано на ГП", "Брак", "На доработке")
OLD_STATUSES = STATUSES[:-1]
DISPOSITIONS = ("Доработка", "Списание", "Использовать как есть")
KINDS = ("visual", "dimensions", "marking", "vswr", "continuity", "insulation", "passport")


def _in(column: str, values) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


REVIEW_CHECKS = {
    "ck_production_qc_review_state": _in("state", ("open", "accepted", "rework", "rejected")),
    "ck_production_qc_review_attempt": "attempt >= 1",
    "ck_production_qc_review_version": "version >= 1",
    "ck_production_qc_review_decided": (
        "(state = 'open' AND decided_at IS NULL) OR "
        "(state <> 'open' AND decided_at IS NOT NULL AND inspector_id IS NOT NULL AND length(trim(inspector_name)) > 0)"),
    "ck_production_qc_review_rework_reason": "state <> 'rework' OR length(trim(reason)) > 0",
    "ck_production_qc_review_reject": (
        "(state = 'rejected' AND defect_number IS NOT NULL AND length(trim(defect_character)) > 0 "
        "AND length(trim(defect_description)) > 0) OR (state <> 'rejected' AND defect_number IS NULL)"),
    "ck_production_qc_review_disposition": (
        "(disposition IS NULL AND disposed_at IS NULL) OR (state = 'rejected' AND "
        + _in("disposition", DISPOSITIONS)
        + " AND disposed_at IS NOT NULL AND length(trim(disposed_by)) > 0 AND length(trim(act_reference)) > 0)"),
    "ck_production_qc_review_box": (
        "box_id IS NULL OR state = 'accepted' OR "
        "(state = 'rejected' AND disposition IN ('Списание', 'Использовать как есть'))"),
}
CHECK_CHECKS = {
    "ck_production_qc_review_check_kind": _in("kind", KINDS),
    "ck_production_qc_review_check_position": "position >= 1",
    "ck_production_qc_review_check_title": "length(trim(title)) > 0",
    "ck_production_qc_review_check_result": (
        "result IS NULL OR (" + _in("result", ("ok", "fail"))
        + " AND checked_at IS NOT NULL AND length(trim(checked_by)) > 0)"),
    "ck_production_qc_review_check_vswr": "vswr_measurement_id IS NULL OR kind = 'vswr'",
}


def upgrade() -> None:
    unknown = op.get_bind().execute(sa.text(
        f"SELECT DISTINCT status FROM {SERIALS} WHERE NOT ({_in('status', OLD_STATUSES)})")).scalars().all()
    if unknown:
        raise RuntimeError(f"{SERIALS}: неизвестные статусы изделий {sorted(unknown)} — CHECK статусов не поставить")
    with op.batch_alter_table(SERIALS) as batch:
        batch.create_check_constraint(SERIAL_STATUS, _in("status", STATUSES))

    op.create_table(
        "production_qc_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("serial_id", sa.Uuid(), sa.ForeignKey("production_serials.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("etk_revision", sa.Integer(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("box_id", sa.Uuid(), sa.ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("inspector_id", sa.Uuid(), sa.ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("inspector_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("defect_number", sa.String(20), nullable=True),
        sa.Column("defect_character", sa.String(255), nullable=False, server_default=""),
        sa.Column("defect_description", sa.Text(), nullable=False, server_default=""),
        sa.Column("disposition", sa.String(32), nullable=True),
        sa.Column("disposed_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("disposed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("act_reference", sa.Text(), nullable=False, server_default=""),
        sa.UniqueConstraint("serial_id", "attempt", name="uq_production_qc_review_serial_attempt"),
        sa.UniqueConstraint("defect_number", name="uq_production_qc_review_defect_number"),
        *(sa.CheckConstraint(sql, name=name) for name, sql in REVIEW_CHECKS.items()),
    )
    op.create_index("ix_production_qc_reviews_serial_id", "production_qc_reviews", ["serial_id"])
    op.create_index("ix_production_qc_reviews_box_id", "production_qc_reviews", ["box_id"])
    op.create_index("ix_production_qc_reviews_state", "production_qc_reviews", ["state"])
    op.create_index("ux_production_qc_review_open", "production_qc_reviews", ["serial_id"], unique=True,
                    sqlite_where=sa.text("state = 'open'"), postgresql_where=sa.text("state = 'open'"))

    op.create_table(
        "production_qc_review_checks",
        sa.Column("review_id", sa.Uuid(), sa.ForeignKey("production_qc_reviews.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("criterion", sa.Text(), nullable=False, server_default=""),
        sa.Column("source", sa.Text(), nullable=False, server_default=""),
        sa.Column("tools", sa.Text(), nullable=False, server_default=""),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("result", sa.String(8), nullable=True),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
        sa.Column("instrument_id", sa.Uuid(), sa.ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("vswr_measurement_id", sa.Uuid(),
                  sa.ForeignKey("production_vswr_measurements.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("checked_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        *(sa.CheckConstraint(sql, name=name) for name, sql in CHECK_CHECKS.items()),
    )


def downgrade() -> None:
    bind = op.get_bind()
    reviews = bind.execute(sa.text("SELECT count(*) FROM production_qc_reviews")).scalar_one()
    rework = bind.execute(sa.text(f"SELECT count(*) FROM {SERIALS} WHERE status = 'На доработке'")).scalar_one()
    if reviews or rework:
        raise RuntimeError(f"ОТК по изделиям (0223): попыток {reviews}, изделий на доработке {rework} — откат потерял бы "
                           "решения ОТК по номерам; восстановите копию базы до 0223")
    op.drop_table("production_qc_review_checks")
    op.drop_index("ux_production_qc_review_open", table_name="production_qc_reviews")
    op.drop_index("ix_production_qc_reviews_state", table_name="production_qc_reviews")
    op.drop_index("ix_production_qc_reviews_box_id", table_name="production_qc_reviews")
    op.drop_index("ix_production_qc_reviews_serial_id", table_name="production_qc_reviews")
    op.drop_table("production_qc_reviews")
    with op.batch_alter_table(SERIALS) as batch:
        batch.drop_constraint(SERIAL_STATUS, type_="check")
