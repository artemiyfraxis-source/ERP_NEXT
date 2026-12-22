"""Контрольный переход ВАЦ и его эталонная кривая становятся данными (СТО ФРАК-002-2026, разд. 14; план «Проверки ВАЦ»,
шаг C1, 22.12.2026).

Раз в неделю ВАЦ проверяют контрольным переходом по его эталонной кривой. До сих пор контрольным считался любой переход,
на чьём файле стояла отметка `is_reference`, а сама отметка переезжала на свежий замер. Теперь:

- `production_vna_control_standards` — назначение: какой переход проверяет какой ВАЦ, только для проверки
  (`control_only`) или ещё и на стенде (`shared`); кто, когда и почему назначил и снял. Действующее назначение одно у
  ВАЦ и одно у перехода (частичные UNIQUE). Назначения закрываются, не удаляются.
- `production_vna_reference_curves` — история эталонных кривых назначения, действующая одна. Составные ключи не дают
  записать чужую или недоказанную кривую: файл — из карточки назначенного перехода, ежемесячная проверка мерами и
  калибровка АКМ — этого же ВАЦ, своего вида и пройденные (вид и «пройдена» — постоянные столбцы под CHECK). Расхождение
  двух подключений — не больше предела; разъём и карточка на каждом порту записаны.
- `production_vna_checks.reference_id` — кривая, с которой сравнивали: у еженедельной проверки всегда, у остальных
  никогда; кривая — этого же ВАЦ.
- `production_vna_bench_items`: контрольный переход, как и СИ, подключают до трёх раз и пишут файлом в карточку.

Строки не меняются. Еженедельным проверкам до этой миграции кривая не придумывается: в PostgreSQL
`ck_vna_check_reference` добавляется NOT VALID (как в 0258), в SQLite (тесты, превью) таблица пересобирается без проверки
старых строк — и следующая её пересборка (batch_alter_table с recreate) должна идти с `PRAGMA ignore_check_constraints =
ON`, как здесь. Столбец `production_instrument_files.is_reference` остаётся.

DESTRUCTIVE = False. Откат отказывает, пока есть назначения, кривые или замеры контрольного перехода, которых прежние
правила не допускают: это записи о точности измерений (СТО п. 15.4).
"""

from alembic import op
import sqlalchemy as sa

revision = "0270_vna_control_standard"
down_revision = "0269_qc_rejected_pieces"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

STANDARDS, CURVES = "production_vna_control_standards", "production_vna_reference_curves"
JOURNAL, ITEMS = "production_vna_checks", "production_vna_bench_items"
INSTRUMENTS, FILES, SESSIONS, USERS = ("production_instruments", "production_instrument_files", "production_vna_sessions",
                                       "identity_users")

# Frozen copies of vna_control_infrastructure, vna_check_infrastructure and vna_session_infrastructure: never import app
# code here.
STANDARD_CHECKS = {
    "ck_vna_control_standards_version": "version >= 1",
    "ck_vna_control_standards_use": "stand_use IN ('control_only','shared')",
    "ck_vna_control_standards_pair": "vna_id <> adapter_id",
    "ck_vna_control_standards_appointed": "length(trim(appointed_by_name)) > 0 AND length(trim(reason)) > 0",
    "ck_vna_control_standards_retired": "(retired_at IS NULL AND retired_by IS NULL AND retired_by_name IS NULL AND "
                                        "retired_reason IS NULL) OR (retired_at IS NOT NULL AND retired_by IS NOT NULL AND "
                                        "retired_by_name IS NOT NULL AND length(trim(retired_by_name)) > 0 AND "
                                        "retired_reason IS NOT NULL AND length(trim(retired_reason)) > 0)",
}
CURVE_CHECKS = {
    "ck_vna_reference_curves_hash": "length(file_sha256) = 64",
    "ck_vna_reference_curves_checks": "kit_check_kind = 'kit_standards' AND calibration_check_kind = 'session' AND "
                                      "checks_passed = TRUE",
    "ck_vna_reference_curves_ports": "length(trim(port1_connector)) > 0 AND length(trim(port2_connector)) > 0 AND "
                                     "port1_card_id <> port2_card_id AND port1_card_id <> adapter_id AND "
                                     "port2_card_id <> adapter_id",
    "ck_vna_reference_curves_agreement": "vswr_dev >= 0 AND vswr_dev <= vswr_limit AND vswr_limit > 0 AND "
                                         "vswr_limit <= 1000 AND s21_dev_db >= 0 AND s21_dev_db <= s21_limit_db AND "
                                         "s21_limit_db > 0 AND s21_limit_db <= 1000",
    "ck_vna_reference_curves_taken": "length(trim(taken_by_name)) > 0 AND length(trim(reason)) > 0",
    "ck_vna_reference_curves_superseded": "(superseded_at IS NULL AND superseded_by IS NULL AND superseded_by_name IS NULL) "
                                          "OR (superseded_at IS NOT NULL AND superseded_by IS NOT NULL AND "
                                          "superseded_by_name IS NOT NULL AND length(trim(superseded_by_name)) > 0)",
}
IN_FORCE = (("uq_vna_control_standards_vna_active", STANDARDS, "vna_id", "retired_at IS NULL"),
            ("uq_vna_control_standards_adapter_active", STANDARDS, "adapter_id", "retired_at IS NULL"),
            ("uq_vna_reference_curves_active", CURVES, "standard_id", "superseded_at IS NULL"))
JOURNAL_OWNER = "uq_vna_check_owner"
REFERENCE_FK = "fk_vna_check_reference"
REFERENCE_CHECK, REFERENCE_SQL = "ck_vna_check_reference", "(kind = 'control_standard') = (reference_id IS NOT NULL)"
OLD_ITEM_CHECKS = {
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc')",
    "ck_vna_bench_items_recorded_file": "recorded_file_id IS NULL OR kind = 'instrument'",
}
NEW_ITEM_CHECKS = {
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc','control_standard')",
    "ck_vna_bench_items_recorded_file": "recorded_file_id IS NULL OR kind IN ('instrument','control_standard')",
}


def _key(name: str, table: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable)


def _item_checks(rules: dict[str, str]) -> None:
    with op.batch_alter_table(ITEMS) as batch:
        for name in rules:
            batch.drop_constraint(name, type_="check")
        for name, rule in rules.items():
            batch.create_check_constraint(name, rule)


def upgrade() -> None:
    op.create_index(JOURNAL_OWNER, JOURNAL, ["instrument_id", "id", "kind", "passed"], unique=True)
    op.create_table(
        STANDARDS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        _key("vna_id", INSTRUMENTS),
        _key("adapter_id", INSTRUMENTS),
        sa.Column("stand_use", sa.String(16), nullable=False),
        sa.Column("appointed_at", sa.DateTime(timezone=True), nullable=False),
        _key("appointed_by", USERS),
        sa.Column("appointed_by_name", sa.String(200), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        _key("retired_by", USERS, nullable=True),
        sa.Column("retired_by_name", sa.String(200), nullable=True),
        sa.Column("retired_reason", sa.String(500), nullable=True),
        *(sa.CheckConstraint(rule, name=name) for name, rule in STANDARD_CHECKS.items()),
        sa.UniqueConstraint("id", "vna_id", "adapter_id", name="uq_vna_control_standards_owner"),
    )
    op.create_table(
        CURVES,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("standard_id", sa.Uuid(), nullable=False),
        sa.Column("vna_id", sa.Uuid(), nullable=False),
        sa.Column("adapter_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("port1_connector", sa.String(64), nullable=False),
        _key("port1_card_id", INSTRUMENTS),
        sa.Column("port2_connector", sa.String(64), nullable=False),
        _key("port2_card_id", INSTRUMENTS),
        _key("session_id", SESSIONS),
        sa.Column("calibration_check_id", sa.Uuid(), nullable=False),
        sa.Column("calibration_check_kind", sa.String(20), nullable=False, server_default="session"),
        sa.Column("kit_check_id", sa.Uuid(), nullable=False),
        sa.Column("kit_check_kind", sa.String(20), nullable=False, server_default="kit_standards"),
        sa.Column("checks_passed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("vswr_dev", sa.Float(), nullable=False),
        sa.Column("vswr_limit", sa.Float(), nullable=False),
        sa.Column("s21_dev_db", sa.Float(), nullable=False),
        sa.Column("s21_limit_db", sa.Float(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        _key("taken_by", USERS),
        sa.Column("taken_by_name", sa.String(200), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        _key("superseded_by", USERS, nullable=True),
        sa.Column("superseded_by_name", sa.String(200), nullable=True),
        *(sa.CheckConstraint(rule, name=name) for name, rule in CURVE_CHECKS.items()),
        sa.ForeignKeyConstraint(["standard_id", "vna_id", "adapter_id"],
                                [f"{STANDARDS}.id", f"{STANDARDS}.vna_id", f"{STANDARDS}.adapter_id"],
                                ondelete="RESTRICT", name="fk_vna_reference_curves_standard"),
        sa.ForeignKeyConstraint(["adapter_id", "file_id"], [f"{FILES}.instrument_id", f"{FILES}.id"],
                                ondelete="RESTRICT", name="fk_vna_reference_curves_file"),
        *(sa.ForeignKeyConstraint(["vna_id", f"{check}_id", f"{check}_kind", "checks_passed"],
                                  [f"{JOURNAL}.{key}" for key in ("instrument_id", "id", "kind", "passed")],
                                  ondelete="RESTRICT", name=f"fk_vna_reference_curves_{check}")
          for check in ("kit_check", "calibration_check")),
        sa.UniqueConstraint("id", "vna_id", name="uq_vna_reference_curves_owner"),
    )
    for name, table, column, where in IN_FORCE:
        op.create_index(name, table, [column], unique=True, sqlite_where=sa.text(where), postgresql_where=sa.text(where))
    if op.get_bind().dialect.name == "postgresql":
        op.add_column(JOURNAL, sa.Column("reference_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(REFERENCE_FK, JOURNAL, CURVES, ["reference_id", "instrument_id"], ["id", "vna_id"],
                              ondelete="RESTRICT")
        op.execute(sa.text(f"ALTER TABLE {JOURNAL} ADD CONSTRAINT {REFERENCE_CHECK} CHECK ({REFERENCE_SQL}) NOT VALID"))
    else:
        # SQLite: the table is rebuilt; earlier weekly rows without a curve are copied as they are.
        op.execute(sa.text("PRAGMA ignore_check_constraints = ON"))
        try:
            with op.batch_alter_table(JOURNAL, recreate="always") as batch:
                batch.add_column(sa.Column("reference_id", sa.Uuid(), nullable=True))
                batch.create_foreign_key(REFERENCE_FK, CURVES, ["reference_id", "instrument_id"], ["id", "vna_id"],
                                         ondelete="RESTRICT")
                batch.create_check_constraint(REFERENCE_CHECK, REFERENCE_SQL)
        finally:
            op.execute(sa.text("PRAGMA ignore_check_constraints = OFF"))
    _item_checks(NEW_ITEM_CHECKS)


def downgrade() -> None:
    bind = op.get_bind()
    kept = {what: count for what, query in (
        ("назначений", f"SELECT count(*) FROM {STANDARDS}"),
        ("эталонных кривых", f"SELECT count(*) FROM {CURVES}"),
        ("замеров контрольного перехода с повтором или файлом",
         f"SELECT count(*) FROM {ITEMS} WHERE kind = 'control_standard' AND (connection_no > 1 OR recorded_file_id IS NOT NULL)"),
    ) if (count := bind.execute(sa.text(query)).scalar_one())}
    if kept:
        raise RuntimeError("0270 откат: есть записи о контрольном переходе ВАЦ ("
                           + ", ".join(f"{what} {count}" for what, count in kept.items())
                           + ") — это записи о точности измерений (СТО ФРАК-002-2026, п. 15.4), откат их потерял бы")
    _item_checks(OLD_ITEM_CHECKS)
    with op.batch_alter_table(JOURNAL) as batch:
        batch.drop_constraint(REFERENCE_CHECK, type_="check")
        batch.drop_constraint(REFERENCE_FK, type_="foreignkey")
        batch.drop_column("reference_id")
    op.drop_table(CURVES)
    op.drop_table(STANDARDS)
    op.drop_index(JOURNAL_OWNER, table_name=JOURNAL)
