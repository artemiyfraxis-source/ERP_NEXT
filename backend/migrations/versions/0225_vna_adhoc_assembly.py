"""«ВАЦ — рабочее место»: a cable assembly put together from the references, measured without a task (owner, 01.12.2026).

«Собрать сборку из базы»: the operator picks connector side A, connector side B, the cable and its length from БД.КОАКС
and the cable references; the norm is the generator's (Γ1 + Γ2 through the cable loss). Such a sweep is a bench item of
its own kind `adhoc`: no СИ, no task and position, the target is the item itself. What was measured is kept on the item
row: `adhoc` (JSON) — the connectors, the cable, the length, the norm with its band — present exactly for this kind.

Changed CHECKs (frozen copies, never imported from app code): the kind list, kind ↔ target (`adhoc` measures the item,
target 'dut') and the repeat rule (an `adhoc` item «на границе» is re-measured: connection 2). Not destructive.

Downgrade refuses (loudly, before touching the table) while `adhoc` rows exist: the old CHECKs cannot hold them and the
bench journal is append-only.

Numbering: the coordinator renumbers / re-parents this revision at merge (0223_production_qc_reviews, PR #1074, is not on
main yet); for now it follows the main head.
"""

from alembic import op
import sqlalchemy as sa

revision = "0225_vna_adhoc_assembly"
down_revision = "0222_production_serial_factory_number"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

TABLE = "production_vna_bench_items"
OLD = {
    "ck_vna_bench_items_kind": "kind IN ('instrument','assembly','load','flex','control_standard','kit_standards')",
    "ck_vna_bench_items_kind_target": "(kind IN ('instrument','assembly','control_standard') AND target = 'dut') OR "
                                      "(kind = 'load' AND target IN ('port1','port2')) OR "
                                      "(kind = 'flex' AND target IN ('port1','port2','thru','thru_bent')) OR "
                                      "(kind = 'kit_standards' AND target IN ('port1','port2','thru'))",
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards')",
}
NEW = {
    "ck_vna_bench_items_kind": "kind IN ('instrument','assembly','load','flex','control_standard','kit_standards','adhoc')",
    "ck_vna_bench_items_kind_target": "(kind IN ('instrument','assembly','control_standard','adhoc') AND target = 'dut') OR "
                                      "(kind = 'load' AND target IN ('port1','port2')) OR "
                                      "(kind = 'flex' AND target IN ('port1','port2','thru','thru_bent')) OR "
                                      "(kind = 'kit_standards' AND target IN ('port1','port2','thru'))",
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc')",
}
ADHOC = ("ck_vna_bench_items_adhoc", "(kind = 'adhoc') = (adhoc IS NOT NULL)")


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("adhoc", sa.JSON(none_as_null=True), nullable=True))
        for name in NEW:
            batch.drop_constraint(name, type_="check")
        for name, check in NEW.items():
            batch.create_check_constraint(name, check)
        batch.create_check_constraint(*ADHOC)


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE} WHERE kind = 'adhoc'")).scalar_one()
    if count:
        raise RuntimeError(f"{TABLE}: {count} замер(ов) сборки из базы (0225) — старые правила их не допускают; "
                           "журнал стенда только дополняется, откат невозможен")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(ADHOC[0], type_="check")
        for name in OLD:
            batch.drop_constraint(name, type_="check")
        for name, check in OLD.items():
            batch.create_check_constraint(name, check)
        batch.drop_column("adhoc")
