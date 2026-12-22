"""Контрольный переход ВАЦ и его эталонная кривая становятся данными (СТО ФРАК-002-2026, разд. 14; план «Проверки ВАЦ»,
шаг C1, 22.12.2026).

Раз в неделю ВАЦ проверяют контрольным переходом по его эталонной кривой. До сих пор контрольным считался любой переход,
на чьём файле стояла отметка `is_reference`, а сама отметка переезжала на свежий замер. Теперь:

- `production_vna_control_standards` — назначение: какой переход проверяет какой ВАЦ, только для проверки
  (`control_only`) или ещё и на стенде (`shared`); кто, когда и почему назначил и снял. Действующее назначение одно у
  ВАЦ и одно у перехода (частичные UNIQUE). Назначения закрываются, не удаляются.
- `production_vna_control_uses` — история применения назначения: строка на каждое решение, кто, когда и почему. Строки не
  меняются и не удаляются (триггер, как в 0218 и 0220). Назначение не может сменить применение без такой строки: составной
  ключ (назначение, версия, применение); таблицы ссылаются друг на друга, поэтому ключ проверяется при COMMIT.
- `production_vna_reference_curves` — история эталонных кривых назначения, действующая одна. Составные ключи не дают
  записать чужую или недоказанную кривую: файл — из карточки назначенного перехода; сеанс, ежемесячная проверка мерами и
  калибровка АКМ — этого же ВАЦ, проверки своего вида и пройденные (вид и «пройдена» — постоянные столбцы под CHECK).
  Действующая кривая бывает только у действующего назначения: `in_force` — TRUE, пока строка действует, и NULL после
  закрытия; ключ (назначение, `in_force`) с NULL не проверяется, поэтому история остаётся. Расхождение двух подключений —
  не больше предела; разъём и карточка на каждом порту записаны.
- `production_vna_sessions` — UNIQUE (id, instrument_id): цель ключа «сеанс этого же ВАЦ». Столбцы сеансов прежние.
- `production_vna_checks.reference_id` — кривая, с которой сравнивали: у еженедельной проверки всегда, у остальных
  никогда; кривая — этого же ВАЦ. Что в новой строке названа действующая кривая, базе не выразить: строка остаётся в
  журнале и после замены кривой. Это проверяет запись в журнал (`VnaCheckRepository.add`) под замком дерева СИ.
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

STANDARDS, USES, CURVES = ("production_vna_control_standards", "production_vna_control_uses",
                           "production_vna_reference_curves")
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
    "ck_vna_control_standards_retired": "(in_force IS NOT NULL AND in_force = TRUE AND retired_at IS NULL AND "
                                        "retired_by IS NULL AND retired_by_name IS NULL AND retired_reason IS NULL) OR "
                                        "(in_force IS NULL AND retired_at IS NOT NULL AND retired_by IS NOT NULL AND "
                                        "retired_by_name IS NOT NULL AND length(trim(retired_by_name)) > 0 AND "
                                        "retired_reason IS NOT NULL AND length(trim(retired_reason)) > 0)",
}
USE_CHECKS = {
    "ck_vna_control_uses_version": "version >= 1",
    "ck_vna_control_uses_use": "stand_use IN ('control_only','shared')",
    "ck_vna_control_uses_set": "length(trim(set_by_name)) > 0 AND length(trim(reason)) > 0",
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
    "ck_vna_reference_curves_superseded": "(in_force IS NOT NULL AND in_force = TRUE AND superseded_at IS NULL AND "
                                          "superseded_by IS NULL AND superseded_by_name IS NULL) OR (in_force IS NULL AND "
                                          "superseded_at IS NOT NULL AND superseded_by IS NOT NULL AND "
                                          "superseded_by_name IS NOT NULL AND length(trim(superseded_by_name)) > 0)",
}
IN_FORCE = (("uq_vna_control_standards_vna_active", STANDARDS, "vna_id", "retired_at IS NULL"),
            ("uq_vna_control_standards_adapter_active", STANDARDS, "adapter_id", "retired_at IS NULL"),
            ("uq_vna_reference_curves_active", CURVES, "standard_id", "superseded_at IS NULL"))
SESSION_OWNER, JOURNAL_OWNER = "uq_vna_sessions_owner", "uq_vna_check_owner"
USE_FK, REFERENCE_FK = "fk_vna_control_standards_use", "fk_vna_check_reference"
REFERENCE_CHECK, REFERENCE_SQL = "ck_vna_check_reference", "(kind = 'control_standard') = (reference_id IS NOT NULL)"
IMMUTABLE = "vna_control_use_immutable"
MESSAGE = "История применения контрольного перехода не меняется (0270)"
# The rules of 0205 / 0223, word for word: the downgrade puts back exactly what they made.
OLD_ITEM_CHECKS = {
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc')",
    "ck_vna_bench_items_recorded_file": "recorded_file_id IS NULL OR kind = 'instrument'",
}
NEW_ITEM_CHECKS = {
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc','control_standard')",
    "ck_vna_bench_items_recorded_file": "recorded_file_id IS NULL OR kind IN ('instrument','control_standard')",
}


def _postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _key(name: str, table: str, *, nullable: bool = False, **options) -> sa.Column:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable, **options)


def _composite(name: str, columns: list[str], table: str, targets: list[str]) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(columns, [f"{table}.{target}" for target in targets], ondelete="RESTRICT", name=name)


def _rules(checks: dict[str, str]) -> list[sa.CheckConstraint]:
    return [sa.CheckConstraint(rule, name=name) for name, rule in checks.items()]


def _item_checks(rules: dict[str, str]) -> None:
    with op.batch_alter_table(ITEMS) as batch:
        for name in rules:
            batch.drop_constraint(name, type_="check")
        for name, rule in rules.items():
            batch.create_check_constraint(name, rule)


def _protect_history() -> None:
    if _postgresql():
        op.execute(f"CREATE FUNCTION {IMMUTABLE}() RETURNS trigger LANGUAGE plpgsql AS $$ "
                   f"BEGIN RAISE EXCEPTION '{MESSAGE}'; END; $$")
        op.execute(f"CREATE TRIGGER {IMMUTABLE} BEFORE UPDATE OR DELETE ON {USES} FOR EACH ROW EXECUTE FUNCTION {IMMUTABLE}()")
        return
    for action in ("UPDATE", "DELETE"):
        op.execute(f"CREATE TRIGGER {IMMUTABLE}_{action.lower()} BEFORE {action} ON {USES} "
                   f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END")


def upgrade() -> None:
    with op.batch_alter_table(SESSIONS) as batch:
        batch.create_unique_constraint(SESSION_OWNER, ["id", "instrument_id"])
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
        sa.Column("appointed_by_name", sa.String(255), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        _key("retired_by", USERS, nullable=True),
        sa.Column("retired_by_name", sa.String(255), nullable=True),
        sa.Column("retired_reason", sa.String(500), nullable=True),
        sa.Column("in_force", sa.Boolean(), nullable=True, server_default=sa.true()),
        *_rules(STANDARD_CHECKS),
        sa.UniqueConstraint("id", "vna_id", "adapter_id", name="uq_vna_control_standards_owner"),
        sa.UniqueConstraint("id", "in_force", name="uq_vna_control_standards_in_force"),
    )
    op.create_table(
        USES,
        _key("standard_id", STANDARDS, primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("stand_use", sa.String(16), nullable=False),
        sa.Column("set_at", sa.DateTime(timezone=True), nullable=False),
        _key("set_by", USERS),
        sa.Column("set_by_name", sa.String(255), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        *_rules(USE_CHECKS),
        sa.UniqueConstraint("standard_id", "version", "stand_use", name="uq_vna_control_uses_current"),
    )
    with op.batch_alter_table(STANDARDS) as batch:
        batch.create_foreign_key(USE_FK, USES, ["id", "version", "stand_use"], ["standard_id", "version", "stand_use"],
                                 deferrable=True, initially="DEFERRED")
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
        sa.Column("session_id", sa.Uuid(), nullable=False),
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
        sa.Column("taken_by_name", sa.String(255), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        _key("superseded_by", USERS, nullable=True),
        sa.Column("superseded_by_name", sa.String(255), nullable=True),
        sa.Column("in_force", sa.Boolean(), nullable=True, server_default=sa.true()),
        *_rules(CURVE_CHECKS),
        _composite("fk_vna_reference_curves_standard", ["standard_id", "vna_id", "adapter_id"], STANDARDS,
                   ["id", "vna_id", "adapter_id"]),
        _composite("fk_vna_reference_curves_in_force", ["standard_id", "in_force"], STANDARDS, ["id", "in_force"]),
        _composite("fk_vna_reference_curves_session", ["session_id", "vna_id"], SESSIONS, ["id", "instrument_id"]),
        _composite("fk_vna_reference_curves_file", ["adapter_id", "file_id"], FILES, ["instrument_id", "id"]),
        *(_composite(f"fk_vna_reference_curves_{check}", ["vna_id", f"{check}_id", f"{check}_kind", "checks_passed"], JOURNAL,
                     ["instrument_id", "id", "kind", "passed"]) for check in ("kit_check", "calibration_check")),
        sa.UniqueConstraint("id", "vna_id", name="uq_vna_reference_curves_owner"),
    )
    for name, table, column, where in IN_FORCE:
        op.create_index(name, table, [column], unique=True, sqlite_where=sa.text(where), postgresql_where=sa.text(where))
    _protect_history()
    if _postgresql():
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
    with op.batch_alter_table(STANDARDS) as batch:   # the two tables point at each other
        batch.drop_constraint(USE_FK, type_="foreignkey")
    op.drop_table(USES)   # with its trigger
    if _postgresql():
        op.execute(f"DROP FUNCTION {IMMUTABLE}()")
    op.drop_table(STANDARDS)
    op.drop_index(JOURNAL_OWNER, table_name=JOURNAL)
    with op.batch_alter_table(SESSIONS) as batch:
        batch.drop_constraint(SESSION_OWNER, type_="unique")
