"""«Коаксиальные разъёмы» — своя таблица `coax_connector_records` (владелец 28–29.10, 08.12.2026: «каждая вкладка в БД —
это отдельная таблица БД»; шаг S3 после «Наконечников» 0252 и «Терминалов» 0253).

- `coax_connector_records`: столбцы записи «Базы данных» (id, tab, display_text, normalized_search, source_sheet,
  sort_key, fields, mirror_key, edited_in_erp); CHECK `tab = 'coax'`; FK (id, tab) → `reference_records` (id, tab),
  DEFERRABLE INITIALLY DEFERRED — строка таблицы всегда зарегистрирована под «Коаксиальными разъёмами»; индекс
  (sort_key, id). Своих проверок карточки у разъёмов в общей таблице не было (проверки контакта 0115 / 0165 отпускают
  «строку другой базы», 0171 про модель БД.ОБ) — переносить нечего.
- Живые строки `tech_operation_records` с tab = 'coax' переходят сюда с теми же id и полями, затем удаляются из общей
  таблицы. Реестр `reference_records` не меняется (тот же id, база 'coax'), журнал «Склад → база данных» ссылается на
  реестр (0251) и не трогается.

Проверки до записи (иначе миграция стоит, ничего не изменено): у строк «Коаксиальных разъёмов» нет архива материалов,
модели оборудования, группы и статуса материалов (их в новой таблице нет — ничего не теряется); множество id строк равно
множеству id реестра под 'coax'; ни один внешний ключ на общую таблицу (`equipment_operation_links.operation_id`, ON
DELETE CASCADE) не указывает на строку «Коаксиальных разъёмов» — удаление не заберёт чужих строк. После копии — число и
множество id в `coax_connector_records` равны исходным, в общей таблице строк 'coax' не осталось; на PostgreSQL CHECK
`ck_tech_operation_records_not_coax` не пускает их обратно. Запись идёт через Core — хук etk_refresh не ставит запросов
на пересборку ЭТК.

Печатает сверку: строки 'coax' в каждой таблице до / после, записи реестра 'coax', строки журнала с record_tab 'coax'.
Откат: строки возвращаются в `tech_operation_records` (та же сверка), таблица удаляется.
DESTRUCTIVE = False: ни одна строка и ни одно значение не теряются.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0254_coax_connector_records"
down_revision: str | None = "0253_terminal_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False
# For app.db_integrity.compare: the coax rows leave the shared table for their own, not lost.
MOVED_ROWS = {"tech_operation_records": ("coax_connector_records",)}

TABLE = "coax_connector_records"
SOURCE = "tech_operation_records"
REGISTRY = "reference_records"
JOURNAL = "reference_stock_links"
TAB = "coax"
FK = "fk_coax_connector_records_owner"
COLUMNS = ("id", "tab", "display_text", "normalized_search", "source_sheet", "sort_key", "fields", "mirror_key",
           "edited_in_erp")
SHOWN = 20


NOT_COAX = "ck_tech_operation_records_not_coax"


def _lock(bind, *names: str) -> None:
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("LOCK TABLE " + ", ".join(names) + " IN ACCESS EXCLUSIVE MODE")


def _table(bind, name: str) -> sa.Table:
    return sa.Table(name, sa.MetaData(), autoload_with=bind)


def _ids(bind, column, *where) -> set:
    return set(bind.execute(sa.select(column).where(*where)).scalars())


def _count(bind, table: sa.Table, *where) -> int:
    return bind.execute(sa.select(sa.func.count()).select_from(table).where(*where)).scalar_one()


def _shown(ids) -> str:
    ordered = sorted(str(identifier) for identifier in ids)
    return ", ".join(ordered[:SHOWN]) + (", …" if len(ordered) > SHOWN else "")


def _copy(bind, target: sa.Table, source: sa.Table, *where) -> None:
    """INSERT … SELECT of the record columns."""
    bind.execute(target.insert().from_select(list(COLUMNS), sa.select(*(source.c[name] for name in COLUMNS))
                                             .where(*where)))


def upgrade() -> None:
    bind = op.get_bind()
    _lock(bind, SOURCE, REGISTRY, JOURNAL)
    source, registry, journal = _table(bind, SOURCE), _table(bind, REGISTRY), _table(bind, JOURNAL)
    coax = source.c.tab == TAB

    odd = _ids(bind, source.c.id, coax, sa.or_(source.c.material_archived.is_(True),
                                               source.c.equipment_model_id.is_not(None),
                                               source.c.material_group != "", source.c.classification_status != ""))
    if odd:
        raise RuntimeError(f"{revision} остановлена, ничего не изменено: у {len(odd)} строк «Коаксиальных разъёмов» есть "
                           f"архив, модель оборудования или группа материалов, которых в {TABLE} нет — {_shown(odd)}")
    moving = _ids(bind, source.c.id, coax)
    registered = _ids(bind, registry.c.id, registry.c.tab == TAB)
    if moving != registered:
        raise RuntimeError(
            f"{revision} остановлена, ничего не изменено: строки «Коаксиальных разъёмов» не сошлись с реестром — "
            f"без записи в реестре: {_shown(moving - registered) or 'нет'}; в реестре без строки: "
            f"{_shown(registered - moving) or 'нет'}")
    # A key into the shared table (`equipment_operation_links.operation_id`, ON DELETE CASCADE) must not hold a coax
    # connector: the delete below would take its rows with it.
    inspector = sa.inspect(bind)
    for name in inspector.get_table_names():
        for key in inspector.get_foreign_keys(name):
            if key["referred_table"] != SOURCE or len(key["constrained_columns"]) != 1:
                continue
            child = _table(bind, name)
            held = _ids(bind, child.c[key["constrained_columns"][0]], child.c[key["constrained_columns"][0]].in_(
                sa.select(source.c.id).where(coax)))
            if held:
                raise RuntimeError(f"{revision} остановлена, ничего не изменено: {name}.{key['constrained_columns'][0]} "
                                   f"ссылается на {len(held)} строк «Коаксиальных разъёмов» — {_shown(held)}")
    tech_before = len(moving)
    links = _count(bind, journal, journal.c.record_tab == TAB)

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
    )
    op.create_index(f"ix_{TABLE}_sort", TABLE, ["sort_key", "id"])
    target = _table(bind, TABLE)
    _copy(bind, target, source, coax)
    copied = _ids(bind, target.c.id)
    if len(copied) != tech_before or copied != moving:
        raise RuntimeError(f"{revision}: копия не сошлась — в {TABLE} {len(copied)} строк, «Коаксиальных разъёмов» было "
                           f"{tech_before}; лишние {_shown(copied - moving) or 'нет'}, нет {_shown(moving - copied) or 'нет'}")
    if bind.dialect.name == "postgresql":
        # The copy left deferred registry-key checks pending; PostgreSQL refuses ALTER TABLE on a table with pending
        # trigger events, so run them now (a copied row without its registry row fails here, before anything else).
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")

    bind.execute(source.delete().where(coax, source.c.id.in_(sa.select(target.c.id))))
    tech_after = _count(bind, source, coax)
    if tech_after:
        raise RuntimeError(f"{revision}: в {SOURCE} осталось {tech_after} строк «Коаксиальных разъёмов»")
    if bind.dialect.name == "postgresql":
        # Constraints, not rollbacks: no coax connector can go back into the shared table (SQLite: the ORM hook guards it).
        op.execute(sa.text(f"ALTER TABLE {SOURCE} ADD CONSTRAINT {NOT_COAX} CHECK (tab <> '{TAB}')"))
    registry_after = _count(bind, registry, registry.c.tab == TAB)
    print(f"{revision}: coax rows {SOURCE} {tech_before} -> {tech_after}, {TABLE} 0 -> {len(copied)} (same ids); "
          f"{REGISTRY} coax {len(registered)} -> {registry_after}; {JOURNAL} rows with record_tab coax {links}")


def downgrade() -> None:
    bind = op.get_bind()
    _lock(bind, TABLE, SOURCE, REGISTRY, JOURNAL)
    source, target, registry, journal = (_table(bind, name) for name in (SOURCE, TABLE, REGISTRY, JOURNAL))
    coax = source.c.tab == TAB
    moving = _ids(bind, target.c.id)
    clash = moving & _ids(bind, source.c.id)
    if clash:
        raise RuntimeError(f"{revision} не откатывается: id из {TABLE} уже есть в {SOURCE} — {_shown(clash)}")
    tech_before = _count(bind, source, coax)

    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        op.execute(sa.text(f"ALTER TABLE {SOURCE} DROP CONSTRAINT IF EXISTS {NOT_COAX}"))
    _copy(bind, source, target)
    back = _ids(bind, source.c.id, coax)
    if len(back) != tech_before + len(moving) or not moving <= back:
        raise RuntimeError(f"{revision}: откат не сошёлся — «Коаксиальных разъёмов» в {SOURCE} {len(back)}, ожидалось "
                           f"{tech_before + len(moving)}")
    op.drop_table(TABLE)
    print(f"{revision} downgrade: coax rows {TABLE} {len(moving)} -> dropped, {SOURCE} {tech_before} -> {len(back)}; "
          f"{REGISTRY} coax {_count(bind, registry, registry.c.tab == TAB)}; {JOURNAL} rows with record_tab coax "
          f"{_count(bind, journal, journal.c.record_tab == TAB)}")
