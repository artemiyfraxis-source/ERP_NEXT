"""Контрольный переход ВАЦ и его эталонная кривая становятся данными (СТО ФРАК-002-2026, разд. 14; план «Проверки ВАЦ»,
шаг C1, 22.12.2026).

Раз в неделю ВАЦ проверяют контрольным переходом по его эталонной кривой. До сих пор контрольным считался любой переход,
на чьём файле стояла отметка `is_reference`, а сама отметка переезжала на свежий замер. Теперь:

- `production_vna_control_standards` — назначение: какой переход проверяет какой ВАЦ, только для проверки
  (`control_only`) или ещё и на стенде (`shared`); кто, когда и почему назначил и снял. Действующее назначение одно у
  ВАЦ и одно у перехода (частичные UNIQUE), и ВАЦ — карточка с программой S2VNA: ключ (карточка, программа), пока
  назначение действует; для него у `production_instruments` — уникальный индекс (id, vna_app).
- `production_vna_control_uses` — история применения назначения: строка на каждое решение, кто, когда и почему.
  Назначение не может сменить применение без такой строки: составной ключ (назначение, версия, применение); таблицы
  ссылаются друг на друга, поэтому ключ проверяется при COMMIT.
- `production_vna_reference_curves` — история эталонных кривых назначения, действующая одна. Составные ключи не дают
  записать чужую или недоказанную кривую: файл — из карточки назначенного перехода; сеанс, ежемесячная проверка мерами и
  калибровка АКМ — этого же ВАЦ, проверки своего вида и пройденные (вид и «пройдена» — постоянные столбцы под CHECK).
  Действующая кривая бывает только у действующего назначения: `in_force` — TRUE, пока строка действует, и NULL после
  закрытия; ключ (назначение, `in_force`) с NULL не проверяется, поэтому история остаётся. Расхождение двух подключений —
  не больше предела; разъём и карточка на каждом порту записаны.
- `production_vna_check_annulments` — аннулированная проверка: непройденная еженедельная или ежемесячная, которая больше не
  останавливает замеры ВАЦ; кто, когда и почему так решил. Сама проверка остаётся в журнале без изменений. На проверку —
  одна строка (первичный ключ). Пройденную проверку, проверку другого ВАЦ и другого вида не пускает составной ключ: вид и
  «не пройдена» — столбцы под CHECK. Кому можно аннулировать (суперадминистратору), спрашивает команда, а не база.
- Журнал проверок `production_vna_checks` и эти четыре таблицы — записи, база не даёт их переписать: функция отказа и
  правило — из 0273. Строка журнала пишется один раз, вместе с вердиктом, и больше не меняется: повтор меры — новая строка,
  аннулирование — строка своей таблицы. История применения и аннулирования не меняются. Назначение и кривую можно только
  закрыть, один раз; закрытую строку не меняют и не открывают снова. Применение меняется только вместе со следующей
  версией — вернуться к прежней нельзя, — и строка истории не появляется раньше этой смены. Не удаляется ничего из этого.
- Подключения проверок в `production_vna_bench_items` (и нагрузки прежней калибровки) тоже не удаляются: по ним записаны
  вердикт и событие о брошенной проверке. Замеры СИ и КБ в той же таблице запрет не держит; меняются все, как прежде.
- В PostgreSQL рядом с каждым запретом удаления — запрет TRUNCATE на всю команду: он срабатывает и на пустой таблице, и
  когда до неё доходит CASCADE от родителя. Каскадных ключей к этим таблицам нет. Триггеров в PostgreSQL 18 (17 отказов и
  «история не раньше смены»), в SQLite 12. Тексты — только здесь, их же ставит на схемы из моделей
  `tests/evidence_guards.py`. Пересборка таблицы в SQLite (batch_alter_table) её триггеры теряет: такая миграция создаёт их
  заново, а перед пересборкой назначений снимает `production_vna_control_uses_not_ahead` (он их читает).
- `production_vna_sessions` — UNIQUE (id, instrument_id): цель ключа «сеанс этого же ВАЦ». Столбцы сеансов прежние.
- `production_vna_checks.reference_id` — кривая, с которой сравнивали: у еженедельной проверки всегда, у остальных
  никогда; кривая — этого же ВАЦ. Что в новой строке названа действующая кривая, базе не выразить: строка остаётся в
  журнале и после замены кривой. Это проверяет запись в журнал (`VnaCheckRepository.add`) под замком дерева СИ.
- `production_vna_bench_items`: контрольный переход, как и СИ, подключают до трёх раз и пишут файлом в карточку.

Строки не меняются. Еженедельным проверкам до этой миграции кривая не придумывается: в PostgreSQL
`ck_vna_check_reference` добавляется NOT VALID (как в 0258), в SQLite (тесты, превью) таблица пересобирается без проверки
старых строк — и следующая её пересборка (batch_alter_table с recreate) должна идти с `PRAGMA ignore_check_constraints =
ON`, как здесь. Столбец `production_instrument_files.is_reference` остаётся. Таблиц, строки которых держит 0273 (замеры,
файлы сеансов ВАЦ, журнал действий), миграция не касается: ни строк, ни триггеров, и в SQLite их не пересобирает.

DESTRUCTIVE = False. Откат отказывает, пока есть назначения, кривые, аннулированные проверки или замеры контрольного
перехода, которых прежние правила не допускают: это записи о точности измерений (СТО п. 15.4).
"""

from __future__ import annotations

from collections.abc import Iterator

from alembic import op
import sqlalchemy as sa

revision = "0274_vna_control_standard"
down_revision = "0273_evidence_rows_immutable"
branch_labels = None
depends_on = None
DESTRUCTIVE = False

STANDARDS, USES, CURVES, ANNULMENTS = ("production_vna_control_standards", "production_vna_control_uses",
                                       "production_vna_reference_curves", "production_vna_check_annulments")
JOURNAL, ITEMS = "production_vna_checks", "production_vna_bench_items"
INSTRUMENTS, FILES, SESSIONS, USERS = ("production_instruments", "production_instrument_files", "production_vna_sessions",
                                       "identity_users")

# Frozen copies of vna_control_infrastructure, vna_check_infrastructure and vna_session_infrastructure: never import app
# code here.
STANDARD_CHECKS = {
    "ck_vna_control_standards_version": "version >= 1",
    "ck_vna_control_standards_use": "stand_use IN ('control_only','shared')",
    "ck_vna_control_standards_pair": "vna_id <> adapter_id",
    "ck_vna_control_standards_vna": "(in_force IS NOT NULL AND vna_app IS NOT NULL AND vna_app = 'S2VNA') OR "
                                    "(in_force IS NULL AND vna_app IS NULL)",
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
ANNULMENT_CHECKS = {
    "ck_vna_check_annulments_check": "kind IN ('control_standard','kit_standards') AND check_passed = FALSE",
    "ck_vna_check_annulments_annulled": "length(trim(annulled_by_name)) > 0 AND length(trim(reason)) > 0",
}
IN_FORCE = (("uq_vna_control_standards_vna_active", STANDARDS, "vna_id", "retired_at IS NULL"),
            ("uq_vna_control_standards_adapter_active", STANDARDS, "adapter_id", "retired_at IS NULL"),
            ("uq_vna_reference_curves_active", CURVES, "standard_id", "superseded_at IS NULL"))
SESSION_OWNER, JOURNAL_OWNER, VNA_CARD = "uq_vna_sessions_owner", "uq_vna_check_owner", "uq_production_instruments_vna_app"
USE_FK, REFERENCE_FK = "fk_vna_control_standards_use", "fk_vna_check_reference"
REFERENCE_CHECK, REFERENCE_SQL = "ck_vna_check_reference", "(kind = 'control_standard') = (reference_id IS NOT NULL)"
# What an appointment and a curve say for good; the rest of their columns closes them (or moves the use to its next version).
APPOINTED = ("id", "vna_id", "adapter_id", "appointed_at", "appointed_by", "appointed_by_name", "reason")
TAKEN = ("id", "standard_id", "vna_id", "adapter_id", "file_id", "file_sha256", "port1_connector", "port1_card_id",
         "port2_connector", "port2_card_id", "session_id", "calibration_check_id", "calibration_check_kind", "kit_check_id",
         "kit_check_kind", "checks_passed", "vswr_dev", "vswr_limit", "s21_dev_db", "s21_limit_db", "reason", "taken_at",
         "taken_by", "taken_by_name")
REFUSE, AHEAD = "evidence_row_refuse", "vna_control_use_ahead"   # the first one is 0273's: its argument is what the refusal says
USE_AHEAD = "Запись о применении контрольного перехода появляется только вместе с его сменой (0274)"
# The words of a refused UPDATE and, when it says something else, of a refused DELETE or TRUNCATE.
KEPT = {
    JOURNAL: ("Журнал проверок ВАЦ только дополняется: запись не меняется и не удаляется (0274)",),
    USES: ("История применения контрольного перехода не меняется и не удаляется (0274)",),
    STANDARDS: ("Назначение контрольного перехода не переписывают: его только закрывают, а применение меняют следующей "
                "версией (0274)", "Назначение контрольного перехода не удаляется: его закрывают (0274)"),
    CURVES: ("Эталонную кривую не переписывают и не удаляют — её заменяют новой (0274)",),
    ANNULMENTS: ("Запись об аннулированной проверке ВАЦ не меняется и не удаляется (0274)",),
}
# What was connected in a check; the other rows of the table are measurements of instruments and assemblies.
OF_A_CHECK = "OLD.kind IN ('load','flex','control_standard','kit_standards')"
CONNECTION_STAYS = "Подключение проверки ВАЦ не удаляется: по нему записаны вердикт и событие о брошенной проверке (0274)"
# The rules of 0205 / 0223, word for word: the downgrade puts back exactly what they made.
OLD_ITEM_CHECKS = {
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc')",
    "ck_vna_bench_items_recorded_file": "recorded_file_id IS NULL OR kind = 'instrument'",
}
NEW_ITEM_CHECKS = {
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc','control_standard')",
    "ck_vna_bench_items_recorded_file": "recorded_file_id IS NULL OR kind IN ('instrument','control_standard')",
}


def _dialect() -> str:
    return op.get_bind().dialect.name


def _postgresql() -> bool:
    return _dialect() == "postgresql"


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


def _rewritten(dialect: str, table: str) -> str | None:
    """When an UPDATE of the row is refused; None — always. An appointment and a curve take one change, their closing, and an
    appointment moves to the next version of its use."""
    if table not in (STANDARDS, CURVES):
        return None
    differs = "IS DISTINCT FROM" if dialect == "postgresql" else "IS NOT"
    said, moves = (TAKEN, ()) if table == CURVES else (APPOINTED, (
        "NEW.version NOT IN (OLD.version, OLD.version + 1)", "(NEW.version = OLD.version AND NEW.stand_use <> OLD.stand_use)"))
    return " OR ".join(("OLD.in_force IS NULL", *(f"NEW.{name} {differs} OLD.{name}" for name in said), *moves))


def _row_guards(dialect: str) -> Iterator[tuple[str, str, str | None, str]]:
    """(table, event, when it is refused — None: always, the words)."""
    for table, words in KEPT.items():
        yield table, "UPDATE", _rewritten(dialect, table), words[0]
        yield table, "DELETE", None, words[-1]
    yield ITEMS, "DELETE", OF_A_CHECK, CONNECTION_STAYS


def _guards(dialect: str) -> Iterator[tuple[str, str, str | None, str]]:
    """The refusals row by row and, in PostgreSQL, one to TRUNCATE beside every one to DELETE: it shows no rows to ask about."""
    for table, event, condition, message in _row_guards(dialect):
        yield table, event, condition, message
        if event == "DELETE" and dialect == "postgresql":
            yield table, "TRUNCATE", None, message


def _name(table: str, event: str) -> str:
    return f"{table}_no_{event.lower()}"


def _text(dialect: str, table: str, event: str, condition: str | None, message: str) -> str:
    head = f"CREATE TRIGGER {_name(table, event)} BEFORE {event} ON {table}"
    when = f" WHEN ({condition})" if condition else ""
    if dialect == "postgresql":
        level = "STATEMENT" if event == "TRUNCATE" else "ROW"
        return f"{head} FOR EACH {level}{when} EXECUTE FUNCTION {REFUSE}('{message}')"
    return f"{head}{when} BEGIN SELECT RAISE(ABORT, '{message}'); END"


NOT_AHEAD = f"{USES}_not_ahead"


def _not_ahead(dialect: str) -> list[str]:
    """The history of the use never runs ahead of the use itself."""
    ahead = f"NEW.version > (SELECT version FROM {STANDARDS} WHERE id = NEW.standard_id)"
    head = f"CREATE TRIGGER {NOT_AHEAD} BEFORE INSERT ON {USES}"
    if dialect == "postgresql":   # no subquery in WHEN there: the function asks
        return [f"CREATE OR REPLACE FUNCTION {AHEAD}() RETURNS trigger LANGUAGE plpgsql AS $$ "
                f"BEGIN IF {ahead} THEN RAISE EXCEPTION '{USE_AHEAD}'; END IF; RETURN NEW; END; $$",
                f"{head} FOR EACH ROW EXECUTE FUNCTION {AHEAD}()"]
    return [f"{head} WHEN ({ahead}) BEGIN SELECT RAISE(ABORT, '{USE_AHEAD}'); END"]


def statements(dialect: str, table: str | None = None) -> list[str]:
    """The texts of the guards for this database: of every table or of one. PostgreSQL has the function of 0273 already."""
    return [*(_text(dialect, *guard) for guard in _guards(dialect) if table in (None, guard[0])),
            *(_not_ahead(dialect) if table in (None, USES) else [])]


def removals(dialect: str, table: str | None = None) -> list[str]:
    """The texts that take the same guards away; the functions stay."""
    names = [(guarded, _name(guarded, event)) for guarded, event, *_ in _guards(dialect)] + [(USES, NOT_AHEAD)]
    return [f"DROP TRIGGER IF EXISTS {name}" + (f" ON {guarded}" if dialect == "postgresql" else "")
            for guarded, name in names if table in (None, guarded)]


def upgrade() -> None:
    with op.batch_alter_table(SESSIONS) as batch:
        batch.create_unique_constraint(SESSION_OWNER, ["id", "instrument_id"])
    op.create_index(JOURNAL_OWNER, JOURNAL, ["instrument_id", "id", "kind", "passed"], unique=True)
    op.create_index(VNA_CARD, INSTRUMENTS, ["id", "vna_app"], unique=True)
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
        sa.Column("vna_app", sa.String(16), nullable=True, server_default="S2VNA"),
        *_rules(STANDARD_CHECKS),
        _composite("fk_vna_control_standards_vna", ["vna_id", "vna_app"], INSTRUMENTS, ["id", "vna_app"]),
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
    op.create_table(
        ANNULMENTS,
        sa.Column("check_id", sa.Uuid(), primary_key=True),
        sa.Column("instrument_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("check_passed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("annulled_at", sa.DateTime(timezone=True), nullable=False),
        _key("annulled_by", USERS),
        sa.Column("annulled_by_name", sa.String(255), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        *_rules(ANNULMENT_CHECKS),
        _composite("fk_vna_check_annulments_check", ["instrument_id", "check_id", "kind", "check_passed"], JOURNAL,
                   ["instrument_id", "id", "kind", "passed"]),
    )
    for name, table, column, where in IN_FORCE:
        op.create_index(name, table, [column], unique=True, sqlite_where=sa.text(where), postgresql_where=sa.text(where))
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
    for statement in statements(_dialect()):   # last: a table rebuilt on SQLite would lose them
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    bind = op.get_bind()
    kept = {what: count for what, query in (
        ("назначений", f"SELECT count(*) FROM {STANDARDS}"),
        ("эталонных кривых", f"SELECT count(*) FROM {CURVES}"),
        ("аннулированных проверок", f"SELECT count(*) FROM {ANNULMENTS}"),
        ("замеров контрольного перехода с повтором или файлом",
         f"SELECT count(*) FROM {ITEMS} WHERE kind = 'control_standard' AND (connection_no > 1 OR recorded_file_id IS NOT NULL)"),
    ) if (count := bind.execute(sa.text(query)).scalar_one())}
    if kept:
        raise RuntimeError("0274 откат: есть записи о проверках ВАЦ ("
                           + ", ".join(f"{what} {count}" for what, count in kept.items())
                           + ") — это записи о точности измерений (СТО ФРАК-002-2026, п. 15.4), откат их потерял бы")
    for statement in removals(_dialect()):   # the journal outlives the tables below; 0273 keeps its triggers and its function
        bind.exec_driver_sql(statement)
    _item_checks(OLD_ITEM_CHECKS)
    op.drop_table(ANNULMENTS)
    with op.batch_alter_table(JOURNAL) as batch:
        batch.drop_constraint(REFERENCE_CHECK, type_="check")
        batch.drop_constraint(REFERENCE_FK, type_="foreignkey")
        batch.drop_column("reference_id")
    op.drop_table(CURVES)
    if _postgresql():   # the two tables point at each other; both are empty here
        op.drop_constraint(USE_FK, STANDARDS, type_="foreignkey")
    op.drop_table(USES)
    op.drop_table(STANDARDS)
    if _postgresql():
        op.execute(f"DROP FUNCTION {AHEAD}()")
    op.drop_index(VNA_CARD, table_name=INSTRUMENTS)
    op.drop_index(JOURNAL_OWNER, table_name=JOURNAL)
    with op.batch_alter_table(SESSIONS) as batch:
        batch.drop_constraint(SESSION_OWNER, type_="unique")
