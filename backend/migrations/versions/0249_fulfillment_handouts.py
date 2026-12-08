"""Комплектация: «Получил» — каждая выдача отдельной записью (владелец 08.12.2026).

New table `fulfillment_handouts`: one row per handout of a kit request — the whole kit, «Выдать набранное», a portion
«выдать на N шт» or a «Довыдача» — written in the same transaction and under the same version check as the issue itself.
A row holds its number within the request (`seq`, 1, 2, …), the kind, the pieces of a portion, when and by whom it was
issued and who received it (a name, and the staff id when the receiver was picked from the staff list).

- FK request_id → fulfillment_requests ON DELETE CASCADE; UNIQUE(request_id, seq) — a replay or a race can't write a
  second row with the same number;
- CHECK kind IN ('whole', 'picked', 'portion', 'extra'); CHECK seq ≥ 1;
- CHECK pieces: NOT NULL and ≥ 1 exactly on a portion, NULL otherwise;
- CHECK the receiver name and the issuer are not blank (`trim` — btrim on PostgreSQL, the same on SQLite, which has no
  btrim);
- receiver_staff_id has no FK: identity is another module (like fulfillment_requests.requester_id).

No backfill: requests issued before this revision have no rows (the screen shows «получатель не записан»).
Downgrade refuses while any row exists — those receivers would be lost. DESTRUCTIVE = False.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0249_fulfillment_handouts"
down_revision: str | None = "0248_fulfillment_portion_issue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

TABLE = "fulfillment_handouts"
KIND_CHECK = "kind IN ('whole', 'picked', 'portion', 'extra')"
PIECES_CHECK = "(kind = 'portion' AND pieces IS NOT NULL AND pieces >= 1) OR (kind <> 'portion' AND pieces IS NULL)"
SEQ_CHECK = "seq >= 1"
RECEIVER_CHECK = "trim(receiver_name) <> ''"
ISSUER_CHECK = "trim(issued_by) <> ''"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "request_id", sa.Uuid(),
            sa.ForeignKey("fulfillment_requests.id", ondelete="CASCADE", name="fk_fulfillment_handouts_request"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("pieces", sa.Integer(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_by", sa.String(255), nullable=False),
        sa.Column("receiver_name", sa.String(255), nullable=False),
        sa.Column("receiver_staff_id", sa.Uuid(), nullable=True),
        sa.UniqueConstraint("request_id", "seq", name="uq_fulfillment_handouts_request_seq"),
        sa.CheckConstraint(KIND_CHECK, name="ck_fulfillment_handouts_kind"),
        sa.CheckConstraint(PIECES_CHECK, name="ck_fulfillment_handouts_pieces"),
        sa.CheckConstraint(SEQ_CHECK, name="ck_fulfillment_handouts_seq"),
        sa.CheckConstraint(RECEIVER_CHECK, name="ck_fulfillment_handouts_receiver"),
        sa.CheckConstraint(ISSUER_CHECK, name="ck_fulfillment_handouts_issued_by"),
    )


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    if count:
        raise RuntimeError(
            f"Откат 0249 невозможен: записано выдач с получателем — {count}; откат их потерял бы. "
            "Восстановите копию базы до обновления."
        )
    op.drop_table(TABLE)
