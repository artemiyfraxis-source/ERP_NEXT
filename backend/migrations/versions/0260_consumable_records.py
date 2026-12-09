"""«Материалы» (БД.МАТ) — живые строки в свою таблицу (владелец 28–29.10, 08.12.2026: «каждая вкладка в БД — это
отдельная таблица БД»; шаг S6 после диаметров 0256).

- Живые строки базы «Материалы» (`tab = 'mat'`, `material_archived = false`; на экране «Расходники» — строки с группой
  «припой/флюс», остальные скрыты, но остаются в данных) → `consumable_records`. Столбцы записи «Базы данных» (id, tab,
  display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp); CHECK `tab = 'mat'`;
  FK (id, tab) → `reference_records` (id, tab), DEFERRABLE INITIALLY DEFERRED; индекс (sort_key, id). Группы и статуса
  материала в новой таблице нет: у живой строки «Материалов» они всегда «other» / «unknown» (0183 — не распознана),
  запись читает их как постоянные.
- Архив 0183 (`material_archived = true`: строки, переданные в «Термоусадку» / «Оболочки», группы tut/ttk/braid/tape/
  corrugated/cambric) остаётся в `tech_operation_records` замороженным (триггер `freeze_legacy_material`), вне реестра —
  как архив БД.ОБ. Реестр `reference_records` не меняется, журнал «Склад → база данных» ссылается на реестр (0251) и не
  трогается. Скрытые строки не переносятся в другие базы — это отдельная задача.
- После 0260 в общей таблице остаются только БД.ОП (op), архив «Материалов» и замороженный архив БД.ОБ (ob).

Все проверки идут до первой записи — если хоть одна не проходит, миграция стоит, ничего не изменено: у живых строк нет
модели оборудования, группа «other» и статус «unknown» (иначе их нечем хранить); множество id живых строк равно
множеству id реестра под «mat»; ни один внешний ключ на общую таблицу (`equipment_operation_links.operation_id`, ON DELETE
CASCADE) не указывает на живую строку «Материалов». После копии — число и множество id в новой таблице равны исходным,
в общей таблице живых строк «Материалов» не осталось, архив не изменился; на PostgreSQL CHECK
`ck_tech_operation_records_live_mat_moved` (`tab <> 'mat' OR material_archived`) не пускает живые строки обратно. Запись
идёт через Core — хук etk_refresh не ставит запросов на пересборку ЭТК.

Печатает сверку: живые строки в каждой таблице до / после, архив «Материалов» до / после, записи реестра под «mat»,
строки журнала с этой базой. Откат: строки возвращаются в `tech_operation_records` с группой «other» и статусом
«unknown» (та же сверка), таблица удаляется. DESTRUCTIVE = False: ни одна строка и ни одно значение не теряются.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0260_consumable_records"
down_revision: str | None = "0259_misreceipt_to_finished"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False
# For app.db_integrity.compare: the live «Материалы» rows leave the shared table for their own, not lost.
MOVED_ROWS = {"tech_operation_records": ("consumable_records",)}

SOURCE = "tech_operation_records"
REGISTRY = "reference_records"
JOURNAL = "reference_stock_links"
TARGET = "consumable_records"
TAB, LABEL = "mat", "Материалы"
LIVE_MAT_MOVED = "ck_tech_operation_records_live_mat_moved"
# What a live «Материалы» row always holds (0183: not recognised); the new table keeps no column for it.
GROUP, STATUS = "other", "unknown"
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


def _live(source: sa.Table):
    return sa.and_(source.c.tab == TAB, source.c.material_archived.is_(False))


def _archived(source: sa.Table):
    return sa.and_(source.c.tab == TAB, source.c.material_archived.is_(True))


def _guard(bind, source: sa.Table, registry: sa.Table, keys: list) -> set:
    """The ids of the live «Материалы» rows that may move; raises before anything is written."""
    live = _live(source)
    odd = _ids(bind, source.c.id, live, sa.or_(source.c.equipment_model_id.is_not(None),
                                               source.c.material_group != GROUP,
                                               source.c.classification_status != STATUS))
    if odd:
        raise RuntimeError(f"{revision} остановлена, ничего не изменено: у {len(odd)} живых строк «{LABEL}» есть модель "
                           f"оборудования или группа / статус не «{GROUP}» / «{STATUS}», которых в {TARGET} нет — "
                           f"{_shown(odd)}")
    moving = _ids(bind, source.c.id, live)
    registered = _ids(bind, registry.c.id, registry.c.tab == TAB)
    if moving != registered:
        raise RuntimeError(
            f"{revision} остановлена, ничего не изменено: живые строки «{LABEL}» не сошлись с реестром — без записи в "
            f"реестре: {_shown(moving - registered) or 'нет'}; в реестре без строки: {_shown(registered - moving) or 'нет'}")
    # A key into the shared table (`equipment_operation_links.operation_id`, ON DELETE CASCADE) must not hold a live
    # «Материалы» row: the delete below would take its rows with it.
    for child, column in keys:
        held = _ids(bind, child.c[column], child.c[column].in_(sa.select(source.c.id).where(live)))
        if held:
            raise RuntimeError(f"{revision} остановлена, ничего не изменено: {child.name}.{column} ссылается на "
                               f"{len(held)} живых строк «{LABEL}» — {_shown(held)}")
    return moving


def upgrade() -> None:
    bind = op.get_bind()
    _lock(bind, SOURCE, REGISTRY, JOURNAL)
    source, registry, journal = _table(bind, SOURCE), _table(bind, REGISTRY), _table(bind, JOURNAL)
    inspector = sa.inspect(bind)
    keys = [(_table(bind, name), key["constrained_columns"][0]) for name in inspector.get_table_names()
            for key in inspector.get_foreign_keys(name)
            if key["referred_table"] == SOURCE and len(key["constrained_columns"]) == 1]

    # Every guard passes before the CREATE: a failing one leaves the database as it was.
    moving = _guard(bind, source, registry, keys)
    archived = _count(bind, source, _archived(source))
    registered = _count(bind, registry, registry.c.tab == TAB)
    links = _count(bind, journal, journal.c.record_tab == TAB)

    op.create_table(
        TARGET,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tab", sa.String(16), nullable=False),
        sa.Column("display_text", sa.String(2000), nullable=False),
        sa.Column("normalized_search", sa.Text(), nullable=False),
        sa.Column("source_sheet", sa.String(255), nullable=False),
        sa.Column("sort_key", sa.String(2000), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("mirror_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("edited_in_erp", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint(f"tab = '{TAB}'", name=f"ck_{TARGET}_tab"),
        sa.ForeignKeyConstraint(["id", "tab"], [f"{REGISTRY}.id", f"{REGISTRY}.tab"], name=f"fk_{TARGET}_owner",
                                deferrable=True, initially="DEFERRED"),
    )
    op.create_index(f"ix_{TARGET}_sort", TARGET, ["sort_key", "id"])
    target = _table(bind, TARGET)

    bind.execute(target.insert().from_select(list(COLUMNS), sa.select(*(source.c[name] for name in COLUMNS))
                                             .where(_live(source))))
    copied = _ids(bind, target.c.id)
    if copied != moving:
        raise RuntimeError(f"{revision}: копия не сошлась — в {TARGET} {len(copied)} строк, живых «{LABEL}» было "
                           f"{len(moving)}; лишние {_shown(copied - moving) or 'нет'}, нет {_shown(moving - copied) or 'нет'}")
    if bind.dialect.name == "postgresql":
        # The copy left deferred registry-key checks pending; PostgreSQL refuses ALTER TABLE on a table with pending
        # trigger events, so run them now (a copied row without its registry row fails here, before anything else).
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")

    bind.execute(source.delete().where(_live(source), source.c.id.in_(sa.select(target.c.id))))
    left = _count(bind, source, _live(source))
    if left:
        raise RuntimeError(f"{revision}: в {SOURCE} осталось {left} живых строк «{LABEL}»")
    kept = _count(bind, source, _archived(source))
    if kept != archived:
        raise RuntimeError(f"{revision}: архив «{LABEL}» в {SOURCE} изменился — было {archived}, стало {kept}")
    if bind.dialect.name == "postgresql":
        # Constraints, not rollbacks: no live «Материалы» row can go back into the shared table (SQLite: the ORM hook
        # guards it); the frozen archive stays.
        op.execute(sa.text(f"ALTER TABLE {SOURCE} ADD CONSTRAINT {LIVE_MAT_MOVED} CHECK (tab <> '{TAB}' OR "
                           "material_archived)"))
    print(f"{revision}: live {TAB} rows {SOURCE} {len(moving)} -> {left}, {TARGET} 0 -> {_count(bind, target)} (same ids); "
          f"archived {TAB} rows {SOURCE} {archived} -> {kept}; {REGISTRY} {TAB} {registered} -> "
          f"{_count(bind, registry, registry.c.tab == TAB)}; {JOURNAL} rows with record_tab {TAB} {links}")


def downgrade() -> None:
    bind = op.get_bind()
    _lock(bind, TARGET, SOURCE, REGISTRY, JOURNAL)
    source, registry, journal = _table(bind, SOURCE), _table(bind, REGISTRY), _table(bind, JOURNAL)
    target = _table(bind, TARGET)
    moving = _ids(bind, target.c.id)
    clash = moving & _ids(bind, source.c.id)
    if clash:
        raise RuntimeError(f"{revision} не откатывается: id из {TARGET} уже есть в {SOURCE} — {_shown(clash)}")
    before = _count(bind, source, _live(source))
    archived = _count(bind, source, _archived(source))

    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        op.execute(sa.text(f"ALTER TABLE {SOURCE} DROP CONSTRAINT IF EXISTS {LIVE_MAT_MOVED}"))
    # Back as 0183 left a live row: not archived, no equipment model, group «other», status «unknown».
    bind.execute(source.insert().from_select(
        [*COLUMNS, "material_archived", "material_group", "classification_status"],
        sa.select(*(target.c[name] for name in COLUMNS), sa.false(), sa.literal(GROUP), sa.literal(STATUS))))
    back = _ids(bind, source.c.id, _live(source))
    if len(back) != before + len(moving) or not moving <= back:
        raise RuntimeError(f"{revision}: откат не сошёлся — живых «{LABEL}» в {SOURCE} {len(back)}, ожидалось "
                           f"{before + len(moving)}")
    op.drop_table(TARGET)
    print(f"{revision} downgrade: live {TAB} rows {TARGET} {len(moving)} -> dropped, {SOURCE} {before} -> {len(back)}; "
          f"archived {TAB} rows {SOURCE} {archived} -> {_count(bind, source, _archived(source))}; {REGISTRY} {TAB} "
          f"{_count(bind, registry, registry.c.tab == TAB)}; {JOURNAL} rows with record_tab {TAB} "
          f"{_count(bind, journal, journal.c.record_tab == TAB)}")
