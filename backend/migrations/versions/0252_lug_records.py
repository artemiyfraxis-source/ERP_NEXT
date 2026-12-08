"""«Наконечники» — своя таблица `lug_records` (владелец 28–29.10, 08.12.2026: «каждая вкладка в БД — это отдельная
таблица БД»; шаг S1 после реестра id 0251).

- `lug_records`: столбцы записи «Базы данных» (id, tab, display_text, normalized_search, source_sheet, sort_key, fields,
  mirror_key, edited_in_erp); CHECK `tab = 'lug'`; FK (id, tab) → `reference_records` (id, tab), DEFERRABLE INITIALLY
  DEFERRED — строка таблицы всегда зарегистрирована под «Наконечниками»; индекс (sort_key, id); проверки карточки
  контакта 0115 / 0165 (пол, Ø изоляции, даташит) — `ck_lug_records_ter_*`, без «строки другой базы».
- Живые строки `tech_operation_records` с tab = 'lug' переходят сюда с теми же id и полями, затем удаляются из общей
  таблицы. Реестр `reference_records` не меняется (тот же id, база 'lug'), журнал «Склад → база данных» ссылается на
  реестр (0251) и не трогается. Остальные базы и проверки общей таблицы не сужаются.

Проверки до записи (иначе миграция стоит, ничего не изменено): у строк «Наконечников» нет архива материалов, модели
оборудования, группы и статуса материалов (их в новой таблице нет — ничего не теряется); множество id строк равно
множеству id реестра под 'lug'. После копии — число и множество id в `lug_records` равны исходным, в общей таблице
строк 'lug' не осталось.
Строки, которые нарушали проверки карточки ещё до этой миграции, переносятся как есть: на PostgreSQL проверки ставятся
`NOT VALID`, на SQLite копия идёт при `PRAGMA ignore_check_constraints`, как в 0115 / 0165.
Запись идёт через Core — хук etk_refresh не ставит запросов на пересборку ЭТК.

Печатает сверку: строки 'lug' в каждой таблице до / после, записи реестра 'lug', строки журнала с record_tab 'lug',
строки вне проверок карточки. Откат: строки возвращаются в `tech_operation_records` (та же сверка), таблица удаляется.
DESTRUCTIVE = False: ни одна строка и ни одно значение не теряются.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0252_lug_records"
down_revision: str | None = "0251_reference_record_registry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False
# For app.db_integrity.compare: the lug rows leave the shared table for their own, not lost.
MOVED_ROWS = {"tech_operation_records": ("lug_records",)}

TABLE = "lug_records"
SOURCE = "tech_operation_records"
REGISTRY = "reference_records"
JOURNAL = "reference_stock_links"
TAB = "lug"
FK = "fk_lug_records_owner"
COLUMNS = ("id", "tab", "display_text", "normalized_search", "source_sheet", "sort_key", "fields", "mirror_key",
           "edited_in_erp")
# The «row of another base» escape of the shared table's card checks (0165), for the downgrade.
SOURCE_OTHER = "tab NOT IN ('ter', 'lug')"
SHOWN = 20


NOT_LUG = "ck_tech_operation_records_not_lug"

def _card_checks(dialect: str, table: str, other: str) -> dict[str, str]:
    """Literal copy of app.modules.references.infrastructure.terminal_card_checks at this revision."""
    def value(key: str) -> str:
        raw = f"json_extract(fields, '$.{key}')" if dialect == "sqlite" else f"(fields ->> '{key}')"
        return f"COALESCE({raw}, '')"

    def number(text: str) -> str:
        if dialect == "sqlite":
            return (f"({text} GLOB '[0-9]*' AND {text} NOT GLOB '*[^0-9.,]*' AND {text} NOT GLOB '*[.,]*[.,]*'"
                    f" AND {text} NOT GLOB '*[.,]')")
        return f"({text} ~ '^[0-9]+([.,][0-9]+)?$')"

    def cast(text: str) -> str:
        return f"CAST(REPLACE({text}, ',', '.') AS {'REAL' if dialect == 'sqlite' else 'NUMERIC'})"

    def positive(text: str) -> str:
        return f"CASE WHEN {text} = '' THEN TRUE WHEN {number(text)} THEN {cast(text)} > 0 ELSE FALSE END"

    def unless_other(sql: str) -> str:
        return f"{other} OR {sql}" if other else sql

    gender, od_from, od_to, sheet = (value(key) for key in ("terGender", "terInsOdFrom", "terInsOdTo", "terDatasheet"))
    return {
        f"ck_{table}_ter_gender": unless_other(f"{gender} IN ('', 'Male', 'Female')"),
        f"ck_{table}_ter_ins_od": unless_other(
            f"(({positive(od_from)}) AND ({positive(od_to)}) AND (CASE WHEN {number(od_from)} AND"
            f" {number(od_to)} THEN {cast(od_from)} <= {cast(od_to)} ELSE TRUE END))"
        ),
        f"ck_{table}_ter_datasheet": unless_other(
            f"{sheet} = '' OR {sheet} LIKE 'http://%' OR {sheet} LIKE 'https://%'"
        ),
    }


def _dialect(bind) -> str:
    return "postgresql" if bind.dialect.name == "postgresql" else "sqlite"


def _lock(bind, *names: str) -> None:
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("LOCK TABLE " + ", ".join(names) + " IN ACCESS EXCLUSIVE MODE")


def _table(bind, name: str) -> sa.Table:
    return sa.Table(name, sa.MetaData(), autoload_with=bind)


def _ids(bind, column, *where) -> set:
    return set(bind.execute(sa.select(column).where(*where)).scalars())


def _count(bind, table: sa.Table, *where) -> int:
    return bind.execute(sa.select(sa.func.count()).select_from(table).where(*where)).scalar_one()


def _outside(bind, name: str, checks: dict[str, str], where: str = "TRUE") -> int:
    condition = " OR ".join(f"NOT ({sql})" for sql in checks.values())
    return bind.execute(sa.text(f"SELECT count(*) FROM {name} WHERE ({where}) AND ({condition})")).scalar_one()


def _shown(ids) -> str:
    ordered = sorted(str(identifier) for identifier in ids)
    return ", ".join(ordered[:SHOWN]) + (", …" if len(ordered) > SHOWN else "")


def _ignore_checks(bind, on: bool) -> None:
    if bind.dialect.name == "sqlite":
        bind.exec_driver_sql(f"PRAGMA ignore_check_constraints = {'ON' if on else 'OFF'}")


def _copy(bind, target: sa.Table, source: sa.Table, *where) -> None:
    """INSERT … SELECT of the record columns; rows outside the card checks go as they are (SQLite)."""
    _ignore_checks(bind, True)
    try:
        bind.execute(target.insert().from_select(list(COLUMNS), sa.select(*(source.c[name] for name in COLUMNS))
                                                 .where(*where)))
    finally:
        _ignore_checks(bind, False)


def upgrade() -> None:
    bind = op.get_bind()
    dialect = _dialect(bind)
    _lock(bind, SOURCE, REGISTRY, JOURNAL)
    source, registry, journal = _table(bind, SOURCE), _table(bind, REGISTRY), _table(bind, JOURNAL)
    lug = source.c.tab == TAB

    odd = _ids(bind, source.c.id, lug, sa.or_(source.c.material_archived.is_(True),
                                              source.c.equipment_model_id.is_not(None),
                                              source.c.material_group != "", source.c.classification_status != ""))
    if odd:
        raise RuntimeError(f"{revision} остановлена, ничего не изменено: у {len(odd)} строк «Наконечников» есть архив, "
                           f"модель оборудования или группа материалов, которых в {TABLE} нет — {_shown(odd)}")
    moving = _ids(bind, source.c.id, lug)
    registered = _ids(bind, registry.c.id, registry.c.tab == TAB)
    if moving != registered:
        raise RuntimeError(
            f"{revision} остановлена, ничего не изменено: строки «Наконечников» не сошлись с реестром — "
            f"без записи в реестре: {_shown(moving - registered) or 'нет'}; в реестре без строки: "
            f"{_shown(registered - moving) or 'нет'}")
    tech_before = len(moving)
    links = _count(bind, journal, journal.c.record_tab == TAB)

    cards = _card_checks(dialect, TABLE, "")
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tab", sa.String(16), nullable=False),
        sa.Column("display_text", sa.String(2000), nullable=False),
        sa.Column("normalized_search", sa.Text(), nullable=False),
        sa.Column("source_sheet", sa.String(255), nullable=False),
        sa.Column("sort_key", sa.String(2000), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("mirror_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("edited_in_erp", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint(f"tab = '{TAB}'", name=f"ck_{TABLE}_tab"),
        sa.ForeignKeyConstraint(["id", "tab"], [f"{REGISTRY}.id", f"{REGISTRY}.tab"], name=FK,
                                deferrable=True, initially="DEFERRED"),
        # SQLite can't add a CHECK later; PostgreSQL adds the card checks after the copy (NOT VALID if needed).
        *(sa.CheckConstraint(sql, name=name) for name, sql in cards.items() if dialect == "sqlite"),
    )
    op.create_index(f"ix_{TABLE}_sort", TABLE, ["sort_key", "id"])
    target = _table(bind, TABLE)
    _copy(bind, target, source, lug)
    copied = _ids(bind, target.c.id)
    if len(copied) != tech_before or copied != moving:
        raise RuntimeError(f"{revision}: копия не сошлась — в {TABLE} {len(copied)} строк, «Наконечников» было "
                           f"{tech_before}; лишние {_shown(copied - moving) or 'нет'}, нет {_shown(moving - copied) or 'нет'}")
    outside = _outside(bind, TABLE, cards)
    if dialect == "postgresql":
        # The copy left deferred registry-key checks pending; PostgreSQL refuses ALTER TABLE on a table with pending
        # trigger events, so run them now (a copied row without its registry row fails here, before anything else).
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        for name, sql in cards.items():
            op.execute(sa.text(f"ALTER TABLE {TABLE} ADD CONSTRAINT {name} CHECK ({sql})" + (" NOT VALID" if outside else "")))

    bind.execute(source.delete().where(lug, source.c.id.in_(sa.select(target.c.id))))
    tech_after = _count(bind, source, lug)
    if tech_after:
        raise RuntimeError(f"{revision}: в {SOURCE} осталось {tech_after} строк «Наконечников»")
    if dialect == "postgresql":
        # Constraints, not rollbacks: no «Наконечник» can go back into the shared table (SQLite: the ORM hook guards it).
        op.execute(sa.text(f"ALTER TABLE {SOURCE} ADD CONSTRAINT {NOT_LUG} CHECK (tab <> '{TAB}')"))
    registry_after = _count(bind, registry, registry.c.tab == TAB)
    print(f"{revision}: lug rows {SOURCE} {tech_before} -> {tech_after}, {TABLE} 0 -> {len(copied)} (same ids); "
          f"{REGISTRY} lug {len(registered)} -> {registry_after}; {JOURNAL} rows with record_tab lug {links}; "
          f"rows outside the card checks {outside}"
          + (" (checks NOT VALID)" if outside and dialect == "postgresql" else ""))


def downgrade() -> None:
    bind = op.get_bind()
    dialect = _dialect(bind)
    _lock(bind, TABLE, SOURCE, REGISTRY, JOURNAL)
    source, target, registry, journal = (_table(bind, name) for name in (SOURCE, TABLE, REGISTRY, JOURNAL))
    lug = source.c.tab == TAB
    moving = _ids(bind, target.c.id)
    clash = moving & _ids(bind, source.c.id)
    if clash:
        raise RuntimeError(f"{revision} не откатывается: id из {TABLE} уже есть в {SOURCE} — {_shown(clash)}")
    tech_before = _count(bind, source, lug)

    if dialect == "postgresql":
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        op.execute(sa.text(f"ALTER TABLE {SOURCE} DROP CONSTRAINT IF EXISTS {NOT_LUG}"))
    outside = _outside(bind, TABLE, _card_checks(dialect, TABLE, ""))
    source_cards = _card_checks(dialect, SOURCE, SOURCE_OTHER)
    if dialect == "postgresql" and outside:
        # Rows the checks never held are moved back as they are; the shared table's checks come back NOT VALID.
        for name in source_cards:
            op.execute(sa.text(f"ALTER TABLE {SOURCE} DROP CONSTRAINT IF EXISTS {name}"))
    _copy(bind, source, target)
    if dialect == "postgresql" and outside:
        for name, sql in source_cards.items():
            op.execute(sa.text(f"ALTER TABLE {SOURCE} ADD CONSTRAINT {name} CHECK ({sql}) NOT VALID"))
    back = _ids(bind, source.c.id, lug)
    if len(back) != tech_before + len(moving) or not moving <= back:
        raise RuntimeError(f"{revision}: откат не сошёлся — «Наконечников» в {SOURCE} {len(back)}, ожидалось "
                           f"{tech_before + len(moving)}")
    op.drop_table(TABLE)
    print(f"{revision} downgrade: lug rows {TABLE} {len(moving)} -> dropped, {SOURCE} {tech_before} -> {len(back)}; "
          f"{REGISTRY} lug {_count(bind, registry, registry.c.tab == TAB)}; {JOURNAL} rows with record_tab lug "
          f"{_count(bind, journal, journal.c.record_tab == TAB)}; rows outside the card checks {outside}")
