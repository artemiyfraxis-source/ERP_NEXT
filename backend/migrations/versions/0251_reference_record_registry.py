"""«База данных»: реестр id записей — первый шаг к «каждая вкладка — своя таблица» (владелец 28–29.10, 08.12.2026).

Schema plus a backfill; nothing visible changes:
- `reference_records` (id PK, tab NOT NULL, UNIQUE (id, tab), CHECK tab in the registered bases) — which base owns each
  live record id, no fields (like `equipment_units` for equipment). Registered bases: every base of
  `tech_operation_records` but БД.ОБ — op, ter, lug, coax, prov, cab_coax, cab_multi, cab_lan, mat, kab_coax, kab_awg.
  Equipment keeps its own identity (`equipment_units`, 0179/0180); heat shrink and coverings keep their own tables and
  journal columns (0183) — the journal's `record_id` never points at them, so they are not registered here.
- Backfill: every live row of `tech_operation_records` — `tab <> 'ob'` and not `material_archived` (the frozen
  archives of 0180 and 0183 are not live; an archived material id is owned by its heat shrink / covering row).
- `reference_stock_links.record_id` FK → `reference_records.id` (was → `tech_operation_records.id`), ON DELETE SET NULL
  kept: a record that moves to the table of its base later (S1+) keeps its journal.

Before anything changes, every journal row with a `record_id` is checked to point at a live registered record. A row
that points at an archived material, a БД.ОБ archive row or nothing stops the migration, named by journal id, record id
and reason — nothing is nulled silently; such a row needs a reviewed forward repair first.

The migration prints a reconciliation: rows per base of `tech_operation_records` (live and archived), registry rows per
base, journal rows checked. Downgrade refuses while a journal row points at an id missing from `tech_operation_records`;
otherwise restores the old FK and drops the registry. DESTRUCTIVE = False.
"""

from collections import Counter
from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0251_reference_record_registry"
down_revision: str | None = "0249_fulfillment_handouts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DESTRUCTIVE = False

TABLE = "reference_records"
JOURNAL = "reference_stock_links"
FK = "fk_reference_stock_links_record_id"
# A literal copy of `infrastructure.REGISTRY_TABS` at this revision.
REGISTRY_TABS = ("op", "ter", "lug", "coax", "prov", "cab_coax", "cab_multi", "cab_lan", "mat", "kab_coax", "kab_awg")
SHOWN = 20


def _tables(bind):
    metadata = sa.MetaData()
    return (sa.Table("tech_operation_records", metadata, autoload_with=bind),
            sa.Table(JOURNAL, metadata, autoload_with=bind))


def _orphans(bind, source, journal):
    """Journal rows whose record is not a live registered record: (journal id, record id, why)."""
    live = sa.select(source.c.id).where(source.c.tab.in_(REGISTRY_TABS), source.c.material_archived.is_(False))
    rows = bind.execute(
        sa.select(journal.c.id, journal.c.record_id, source.c.tab, source.c.material_archived)
        .select_from(journal.outerjoin(source, source.c.id == journal.c.record_id))
        .where(journal.c.record_id.is_not(None), journal.c.record_id.not_in(live))
        .order_by(journal.c.id))
    return [(row.id, row.record_id, "записи нет" if row.tab is None else "архив материалов" if row.material_archived
             else "архив БД.ОБ" if row.tab == "ob" else f"база {row.tab}") for row in rows]


def _lock(bind, *names):
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("LOCK TABLE " + ", ".join(names) + " IN ACCESS EXCLUSIVE MODE")


def upgrade() -> None:
    bind = op.get_bind()
    _lock(bind, "tech_operation_records", JOURNAL)
    source, journal = _tables(bind)
    orphans = _orphans(bind, source, journal)
    if orphans:
        raise RuntimeError(
            f"0251 остановлена, ничего не изменено: {len(orphans)} строк журнала «склад → база данных» ссылаются не на "
            "живую запись «Базы данных» — " + "; ".join(f"{link} → {record} ({why})" for link, record, why in
                                                         orphans[:SHOWN])
            + ("; …" if len(orphans) > SHOWN else "") + ". Нужна проверенная правка вперёд, затем обновление ещё раз.")
    unknown = bind.execute(sa.select(source.c.tab, sa.func.count()).where(
        source.c.tab.not_in(("ob", *REGISTRY_TABS))).group_by(source.c.tab)).all()
    if unknown:
        raise RuntimeError("0251 остановлена, ничего не изменено: записи неизвестных баз — "
                           + ", ".join(f"{tab}={count}" for tab, count in unknown))

    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tab", sa.String(16), nullable=False),
        sa.UniqueConstraint("id", "tab", name="uq_reference_records_owner"),
        sa.CheckConstraint("tab IN (" + ", ".join(f"'{tab}'" for tab in REGISTRY_TABS) + ")",
                           name="ck_reference_records_tab"),
    )
    registry = sa.Table(TABLE, sa.MetaData(), autoload_with=bind)
    bind.execute(registry.insert().from_select(["id", "tab"], sa.select(source.c.id, source.c.tab).where(
        source.c.tab.in_(REGISTRY_TABS), source.c.material_archived.is_(False))))

    by_tab = Counter()
    archived = Counter()
    for tab, is_archived, count in bind.execute(sa.select(source.c.tab, source.c.material_archived, sa.func.count())
                                                .group_by(source.c.tab, source.c.material_archived)):
        (archived if is_archived or tab == "ob" else by_tab)[tab] += count
    registered = Counter(dict(bind.execute(sa.select(registry.c.tab, sa.func.count()).group_by(registry.c.tab)).all()))
    if registered != by_tab:
        raise RuntimeError(f"0251: реестр не сошёлся с живыми записями: реестр {dict(registered)}, записи {dict(by_tab)}")
    links = bind.execute(sa.select(sa.func.count()).select_from(journal).where(journal.c.record_id.is_not(None))).scalar_one()

    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
    with op.batch_alter_table(JOURNAL) as batch:
        batch.drop_constraint(FK, type_="foreignkey")
        batch.create_foreign_key(FK, TABLE, ["record_id"], ["id"], ondelete="SET NULL")
    if _orphans(bind, *_tables(bind)):
        raise RuntimeError("0251: журнал изменился при переносе ключа")
    print(f"0251_reference_record_registry: tech_operation_records live {dict(sorted(by_tab.items()))}, "
          f"archived {dict(sorted(archived.items()))}; reference_records {dict(sorted(registered.items()))} "
          f"= {sum(registered.values())}; journal rows with record_id checked {links}, outside the registry 0")


def downgrade() -> None:
    bind = op.get_bind()
    _lock(bind, TABLE, "tech_operation_records", JOURNAL)
    source, journal = _tables(bind)
    lost = bind.execute(sa.select(journal.c.id, journal.c.record_id).where(
        journal.c.record_id.is_not(None), journal.c.record_id.not_in(sa.select(source.c.id))).order_by(journal.c.id)).all()
    if lost:
        raise RuntimeError(
            f"0251 не откатывается: {len(lost)} строк журнала ссылаются на запись, которой нет в tech_operation_records — "
            + "; ".join(f"{link} → {record}" for link, record in lost[:SHOWN]) + ("; …" if len(lost) > SHOWN else ""))
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
    with op.batch_alter_table(JOURNAL) as batch:
        batch.drop_constraint(FK, type_="foreignkey")
        batch.create_foreign_key(FK, "tech_operation_records", ["record_id"], ["id"], ondelete="SET NULL")
    op.drop_table(TABLE)
