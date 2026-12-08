"""Провода и кабели — у каждой базы своя таблица (владелец 28–29.10, 08.12.2026: «каждая вкладка в БД — это отдельная
таблица БД»; шаг S4 после «Наконечников» 0252, «Терминалов» 0253 и «Коаксиальных разъёмов» 0254).

- «Монтажные провода» (prov) → `wire_records`, «Коаксиальные кабели» (cab_coax) → `coax_cable_records`, «Многожильные
  кабели» (cab_multi) → `multi_cable_records`, «Кабели Ethernet» (cab_lan) → `lan_cable_records`. Столбцы записи «Базы
  данных» (id, tab, display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp);
  CHECK `tab = '<база>'`; FK (id, tab) → `reference_records` (id, tab), DEFERRABLE INITIALLY DEFERRED; индекс
  (sort_key, id). Своих проверок карточки у проводов и кабелей в общей таблице нет (хранимый `cable_kind` убран в 0165,
  вид кабеля следует из базы) — переносить нечего. Структурные `hookup_wires` / `coax_cables` / `wire_gauges` (0089) не
  трогаются.
- Живые строки `tech_operation_records` этих четырёх баз переходят в свои таблицы с теми же id и полями (провод — строка
  на цвет, марки кабелей — ключи связи БД.КОАКС: значения не меняются), затем удаляются из общей таблицы. Реестр
  `reference_records` не меняется, журнал «Склад → база данных» ссылается на реестр (0251) и не трогается.

Все проверки идут до первой записи — если хоть одна база не проходит, миграция стоит, ничего не изменено: у строк нет
архива материалов, модели оборудования, группы и статуса материалов (их в новых таблицах нет); множество id строк базы
равно множеству id реестра под ней; ни один внешний ключ на общую таблицу (`equipment_operation_links.operation_id`, ON
DELETE CASCADE) не указывает на строку провода или кабеля. После копии — число и множество id в каждой новой таблице
равны исходным, в общей таблице строк этих баз не осталось; на PostgreSQL CHECK `ck_tech_operation_records_not_<база>`
не пускает их обратно. Запись идёт через Core — хук etk_refresh не ставит запросов на пересборку ЭТК.

Печатает сверку по строке на базу: строки в каждой таблице до / после, записи реестра, строки журнала с этой базой.
Откат: строки возвращаются в `tech_operation_records` (та же сверка), таблицы удаляются.
DESTRUCTIVE = False: ни одна строка и ни одно значение не теряются.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0255_cable_records"
down_revision: str | None = "0254_coax_connector_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False
# For app.db_integrity.compare: the wire and cable rows leave the shared table for their own, not lost.
MOVED_ROWS = {"tech_operation_records": ("wire_records", "coax_cable_records", "multi_cable_records",
                                         "lan_cable_records")}

SOURCE = "tech_operation_records"
REGISTRY = "reference_records"
JOURNAL = "reference_stock_links"
# base → (its own table, the base in the genitive for the messages)
TABS = {
    "prov": ("wire_records", "Монтажных проводов"),
    "cab_coax": ("coax_cable_records", "Коаксиальных кабелей"),
    "cab_multi": ("multi_cable_records", "Многожильных кабелей"),
    "cab_lan": ("lan_cable_records", "Кабелей Ethernet"),
}
NOT_TAB = {tab: f"ck_tech_operation_records_not_{tab}" for tab in TABS}
COLUMNS = ("id", "tab", "display_text", "normalized_search", "source_sheet", "sort_key", "fields", "mirror_key",
           "edited_in_erp")
SHOWN = 20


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


def _guard(bind, source: sa.Table, registry: sa.Table, keys: list, tab: str) -> set:
    """The ids of the base `tab` that may move; raises before anything is written."""
    rows, label = source.c.tab == tab, TABS[tab][1]
    odd = _ids(bind, source.c.id, rows, sa.or_(source.c.material_archived.is_(True),
                                               source.c.equipment_model_id.is_not(None),
                                               source.c.material_group != "", source.c.classification_status != ""))
    if odd:
        raise RuntimeError(f"{revision} остановлена, ничего не изменено: у {len(odd)} строк «{label}» есть архив, "
                           f"модель оборудования или группа материалов, которых в {TABS[tab][0]} нет — {_shown(odd)}")
    moving = _ids(bind, source.c.id, rows)
    registered = _ids(bind, registry.c.id, registry.c.tab == tab)
    if moving != registered:
        raise RuntimeError(
            f"{revision} остановлена, ничего не изменено: строки «{label}» не сошлись с реестром — без записи в реестре: "
            f"{_shown(moving - registered) or 'нет'}; в реестре без строки: {_shown(registered - moving) or 'нет'}")
    # A key into the shared table (`equipment_operation_links.operation_id`, ON DELETE CASCADE) must not hold a wire or
    # a cable: the delete below would take its rows with it.
    for child, column in keys:
        held = _ids(bind, child.c[column], child.c[column].in_(sa.select(source.c.id).where(rows)))
        if held:
            raise RuntimeError(f"{revision} остановлена, ничего не изменено: {child.name}.{column} ссылается на "
                               f"{len(held)} строк «{label}» — {_shown(held)}")
    return moving


def upgrade() -> None:
    bind = op.get_bind()
    _lock(bind, SOURCE, REGISTRY, JOURNAL)
    source, registry, journal = _table(bind, SOURCE), _table(bind, REGISTRY), _table(bind, JOURNAL)
    inspector = sa.inspect(bind)
    keys = [(_table(bind, name), key["constrained_columns"][0]) for name in inspector.get_table_names()
            for key in inspector.get_foreign_keys(name)
            if key["referred_table"] == SOURCE and len(key["constrained_columns"]) == 1]

    # Every base passes every guard before the first CREATE: one failing base leaves the database as it was.
    moving = {tab: _guard(bind, source, registry, keys, tab) for tab in TABS}
    registered = {tab: len(ids) for tab, ids in moving.items()}
    links = {tab: _count(bind, journal, journal.c.record_tab == tab) for tab in TABS}

    targets = {}
    for tab, (name, _label) in TABS.items():
        op.create_table(
            name,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tab", sa.String(16), nullable=False),
            sa.Column("display_text", sa.String(2000), nullable=False),
            sa.Column("normalized_search", sa.Text(), nullable=False),
            sa.Column("source_sheet", sa.String(255), nullable=False),
            sa.Column("sort_key", sa.String(2000), nullable=False),
            sa.Column("fields", sa.JSON(), nullable=False),
            sa.Column("mirror_key", sa.String(64), nullable=False, server_default=""),
            sa.Column("edited_in_erp", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.CheckConstraint(f"tab = '{tab}'", name=f"ck_{name}_tab"),
            sa.ForeignKeyConstraint(["id", "tab"], [f"{REGISTRY}.id", f"{REGISTRY}.tab"], name=f"fk_{name}_owner",
                                    deferrable=True, initially="DEFERRED"),
        )
        op.create_index(f"ix_{name}_sort", name, ["sort_key", "id"])
        targets[tab] = _table(bind, name)

    for tab, target in targets.items():
        _copy(bind, target, source, source.c.tab == tab)
        copied = _ids(bind, target.c.id)
        if copied != moving[tab]:
            raise RuntimeError(f"{revision}: копия не сошлась — в {target.name} {len(copied)} строк, «{TABS[tab][1]}» "
                               f"было {len(moving[tab])}; лишние {_shown(copied - moving[tab]) or 'нет'}, нет "
                               f"{_shown(moving[tab] - copied) or 'нет'}")
    if bind.dialect.name == "postgresql":
        # The copies left deferred registry-key checks pending; PostgreSQL refuses ALTER TABLE on a table with pending
        # trigger events, so run them now (a copied row without its registry row fails here, before anything else).
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")

    left = {}
    for tab, target in targets.items():
        bind.execute(source.delete().where(source.c.tab == tab, source.c.id.in_(sa.select(target.c.id))))
        left[tab] = _count(bind, source, source.c.tab == tab)
        if left[tab]:
            raise RuntimeError(f"{revision}: в {SOURCE} осталось {left[tab]} строк «{TABS[tab][1]}»")
    if bind.dialect.name == "postgresql":
        # Constraints, not rollbacks: no wire or cable can go back into the shared table (SQLite: the ORM hook guards it).
        for tab in TABS:
            op.execute(sa.text(f"ALTER TABLE {SOURCE} ADD CONSTRAINT {NOT_TAB[tab]} CHECK (tab <> '{tab}')"))
    for tab, target in targets.items():
        print(f"{revision}: {tab} rows {SOURCE} {len(moving[tab])} -> {left[tab]}, {target.name} 0 -> "
              f"{_count(bind, target)} (same ids); {REGISTRY} {tab} {registered[tab]} -> "
              f"{_count(bind, registry, registry.c.tab == tab)}; {JOURNAL} rows with record_tab {tab} {links[tab]}")


def downgrade() -> None:
    bind = op.get_bind()
    names = [name for name, _label in TABS.values()]
    _lock(bind, *names, SOURCE, REGISTRY, JOURNAL)
    source, registry, journal = _table(bind, SOURCE), _table(bind, REGISTRY), _table(bind, JOURNAL)
    targets = {tab: _table(bind, name) for tab, (name, _label) in TABS.items()}
    present = _ids(bind, source.c.id)
    moving = {tab: _ids(bind, target.c.id) for tab, target in targets.items()}
    for tab, ids in moving.items():
        clash = ids & present
        if clash:
            raise RuntimeError(f"{revision} не откатывается: id из {targets[tab].name} уже есть в {SOURCE} — "
                               f"{_shown(clash)}")
    before = {tab: _count(bind, source, source.c.tab == tab) for tab in TABS}

    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        for tab in TABS:
            op.execute(sa.text(f"ALTER TABLE {SOURCE} DROP CONSTRAINT IF EXISTS {NOT_TAB[tab]}"))
    back = {}
    for tab, target in targets.items():
        _copy(bind, source, target)
        back[tab] = _ids(bind, source.c.id, source.c.tab == tab)
        if len(back[tab]) != before[tab] + len(moving[tab]) or not moving[tab] <= back[tab]:
            raise RuntimeError(f"{revision}: откат не сошёлся — «{TABS[tab][1]}» в {SOURCE} {len(back[tab])}, "
                               f"ожидалось {before[tab] + len(moving[tab])}")
    for name in names:
        op.drop_table(name)
    for tab, (name, _label) in TABS.items():
        print(f"{revision} downgrade: {tab} rows {name} {len(moving[tab])} -> dropped, {SOURCE} {before[tab]} -> "
              f"{len(back[tab])}; {REGISTRY} {tab} {_count(bind, registry, registry.c.tab == tab)}; {JOURNAL} rows "
              f"with record_tab {tab} {_count(bind, journal, journal.c.record_tab == tab)}")
