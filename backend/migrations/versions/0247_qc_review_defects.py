"""ОТК «Принять партию» (владелец 07.12.2026): дефекты отсеянного изделия — несколько на попытку ОТК.

Строка — дефект попытки ОТК изделия (`production_qc_reviews`): порядок, код СТО (свой текст — без кода), название,
класс СТО, где и что именно. Пишется для каждого изделия, отсеянного при приёмке партией (`qc_items.accept_batch`).
Только новая таблица: существующие строки не меняются. DESTRUCTIVE = False. Откат удаляет таблицу, пока в ней нет
дефектов.
"""

from alembic import op
import sqlalchemy as sa

revision: str = "0247_qc_review_defects"
down_revision: str | None = "0246_archive_factory_numbers"
branch_labels = None
depends_on = None
DESTRUCTIVE = False


def upgrade() -> None:
    op.create_table(
        "production_qc_review_defects",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("review_id", sa.Uuid(), sa.ForeignKey("production_qc_reviews.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(32), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("defect_class", sa.String(32), nullable=True),
        sa.Column("location", sa.String(500), nullable=False),
        sa.UniqueConstraint("review_id", "position", name="uq_production_qc_review_defect_position"),
        sa.CheckConstraint("position >= 1", name="ck_production_qc_review_defect_position"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_production_qc_review_defect_name"),
        sa.CheckConstraint("length(trim(location)) > 0", name="ck_production_qc_review_defect_location"),
        sa.CheckConstraint("code IS NULL OR length(trim(code)) > 0", name="ck_production_qc_review_defect_code"),
    )
    op.create_index("ix_production_qc_review_defects_review_id", "production_qc_review_defects", ["review_id"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM production_qc_review_defects LIMIT 1")).first():
        raise RuntimeError("Cannot remove ОТК review defects: откат потерял бы дефекты отсеянных изделий")
    op.drop_index("ix_production_qc_review_defects_review_id", table_name="production_qc_review_defects")
    op.drop_table("production_qc_review_defects")
