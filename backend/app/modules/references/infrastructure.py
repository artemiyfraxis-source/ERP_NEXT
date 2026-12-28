"""SQLAlchemy persistence for editable maps and technology snapshots."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import logging
from decimal import Decimal
import re
from types import MappingProxyType
from typing import Sequence
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, Uuid,
    bindparam, delete, false as sa_false, func, insert, inspect as sa_inspect, literal, null, select, text, union_all, update,
)
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, declared_attr, mapped_column, sessionmaker
from sqlalchemy.orm.util import identity_key
from sqlalchemy.ext.declarative import AbstractConcreteBase

from app.shared.advisory_lock import lock_key
from app.shared.persistence import AuditEventRow, Base, SqlAlchemyAuditRepository

from .cable_structure import (
    ALIAS_KINDS, LAYERS, PARAMS, CoaxAlias, CoaxAttenuation, CoaxCard, CoaxConnector, CoaxDocument, CoaxLayer, CoaxMarker, CoaxNames,
    HookupWire, WireGauge, same_card,
)
from .cables import cable_mark
from .search_text import search_rows, search_words
from .domain import (
    EDITABLE_TABS, EQUIPMENT_TABS, MAP_KINDS, MATERIAL_TABS, SCREEN_GROUPS, TERMINAL_TABS, TERMINAL_TITLES, ReferenceEntry, ReferenceKind, StockArticle, StockLinkChange, StockLinkEntry,
    MapChange, SnapshotSkips, StockLinkEvent, maps_changed_words, TechOperationRecord, TechOperationTab, ReferenceValidationError, TerminalTwin, TerminalTwinError, family_root,
    NO_MARK_REASON, WIRE_KEY_MAX, wire_color_words, wire_row_keys, wire_taken_words,
)
from .equipment_catalogs import CATALOG_TABLES, equipment_tab
from .equipment import INV_KEY, field as equipment_field
from .material_catalogs import prepare as prepare_material
from .technology import PART_KEY_MAX, PART_KEY_MIN, TerminalRecord, part_cells, part_keys, row_article, terminal_parts

_log = logging.getLogger(__name__)


class ReferenceEntryRow(Base):
    __tablename__ = "reference_entries"
    __table_args__ = (
        Index("ux_reference_entries_kind_key", "kind", "normalized_key", unique=True),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String(2048), nullable=False)
    normalized_key: Mapped[str] = mapped_column(String(512), nullable=False)
    value: Mapped[str] = mapped_column(String(512), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)


def terminal_card_checks(dialect: str, table: str = "tech_operation_records", other: str | None = None) -> dict[str, str]:
    """БД.ТЕР contact card CHECKs over the JSON `fields` (migration 0115 holds a literal copy; 0165 extended them to
    «Наконечники», a tab of its own since — `TER_CARD_OTHER`): gender Male / Female or empty; insulation Ø from / to a
    positive number (decimal point or comma), from ≤ to; datasheet a http(s) link.
    `table` names the checks; `other` is the «row of another base» escape (default `TER_CARD_OTHER`; "" — none, the
    table holds one terminal base only: `lug_records` / `terminal_records`, migrations 0252 / 0253 hold literal copies).
    CASE keeps a text from being cast before it is known to be a number (PostgreSQL does not order AND / OR)."""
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

    gender, od_from, od_to, sheet = (value(key) for key in ("terGender", "terInsOdFrom", "terInsOdTo", "terDatasheet"))
    other = TER_CARD_OTHER if other is None else other

    def unless_other(sql: str) -> str:
        return f"{other} OR {sql}" if other else sql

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


# A row of neither «Терминалы» nor «Наконечники»: the card CHECKs hold on both (migration 0165 holds a literal copy).
# Both bases have tables of their own since 0252 / 0253, so in `tech_operation_records` these checks hold no live row
# (kept as they are: a migration on main is never edited; PostgreSQL CHECKs `ck_tech_operation_records_not_lug/ter`).
TER_CARD_OTHER = "tab NOT IN (" + ", ".join(f"'{tab.value}'" for tab in TERMINAL_TABS) + ")"
# Every record is in a known base, «ter» first (migration 0165 holds a literal copy; a new tab widens it in a migration).
TAB_CHECK = "tab IN (" + ", ".join(f"'{tab.value}'" for tab in sorted(
    (tab for tab in TechOperationTab if tab not in (*EQUIPMENT_TABS[1:], *MATERIAL_TABS[1:])), key=lambda tab: (tab != TechOperationTab.TERMINAL, list(TechOperationTab).index(tab)))) + ")"


# --- Equipment identity (owner 05.11.2026: «связка должна быть не через название, а через идентификатор»; 0171) ---

EQUIPMENT_ROLES = ("operational", "supporting")  # «операционное» does operations, «обеспечивающее» serves machines
OP_LINK_COLUMNS = ("Машина", "Инструмент", "Апликаторы / модули")  # БД.ОП cells that name an equipment model
UNIT_LINK_KINDS = ("tool", "serves")  # matrix → its tool («Для инструмента»); compressor / chiller → a unit it serves
# A БД.ОБ unit always has a model, any other record never (migration 0171 holds a literal copy).
OB_MODEL_CHECK = ("(tab = 'ob' AND equipment_model_id IS NOT NULL) OR (tab <> 'ob' AND equipment_model_id IS NULL)")


class EquipmentModelRow(Base):
    """A model of equipment: the units of БД.ОБ that are one machine («ОБ.070.1…8»). Name, article and maker are
    editable attributes — links go to the id."""
    __tablename__ = "equipment_models"
    __table_args__ = (
        CheckConstraint("role IN ('operational', 'supporting')", name="ck_equipment_models_role"),
        CheckConstraint("screen_group IS NULL OR screen_group IN ("
                        + ", ".join(f"'{code}'" for code in SCREEN_GROUPS) + ")",
                        name="ck_equipment_models_screen_group"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default="")
    article: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default="")
    maker: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default="")
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="operational", server_default="operational")
    # False — the role was given by default (or by a word of the name), the owner has not confirmed it (the report).
    role_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    # «Группа на экране» (owner 21.11.2026, migration 0216): a code of `domain.SCREEN_GROUPS`; NULL — the keyword rule.
    screen_group: Mapped[str | None] = mapped_column(String(16), nullable=True)


class EquipmentUnitRow(Base):
    """Stable physical identity. Deferred reciprocal FKs enforce exactly one owning catalog at COMMIT."""
    __tablename__ = "equipment_units"
    __table_args__ = (
        UniqueConstraint("id", "catalog", "model_id", name="uq_equipment_units_owner"),
        CheckConstraint(" OR ".join(
            "(" + " AND ".join([f"catalog = '{tab}'", f"{tab}_id IS NOT NULL", f"{tab}_id = id",
                                *(f"{other}_id IS NULL" for other in CATALOG_TABLES if other != tab)]) + ")"
            for tab in CATALOG_TABLES), name="ck_equipment_units_one_owner"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    model_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("equipment_models.id", ondelete="RESTRICT"), nullable=False)
    catalog: Mapped[str] = mapped_column(String(16), nullable=False)
    ob_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("equipment_machines.id", name="fk_equipment_units_ob", use_alter=True, deferrable=True, initially="DEFERRED"))
    ob_measuring_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("equipment_measuring_units.id", name="fk_equipment_units_ob_measuring", use_alter=True, deferrable=True, initially="DEFERRED"))
    ob_support_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("equipment_support_units.id", name="fk_equipment_units_ob_support", use_alter=True, deferrable=True, initially="DEFERRED"))
    ob_applicators_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("equipment_applicators.id", name="fk_equipment_units_ob_applicators", use_alter=True, deferrable=True, initially="DEFERRED"))
    ob_dies_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("equipment_dies.id", name="fk_equipment_units_ob_dies", use_alter=True, deferrable=True, initially="DEFERRED"))
    ob_tools_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("equipment_tools.id", name="fk_equipment_units_ob_tools", use_alter=True, deferrable=True, initially="DEFERRED"))


class EquipmentRecordRow(AbstractConcreteBase, Base):
    """Mapped UNION ALL reader; writes use the concrete owning catalog class."""
    strict_attrs = True
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    tab: Mapped[str] = mapped_column(String(16), nullable=False)
    equipment_model_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    display_text: Mapped[str] = mapped_column(String(2000), nullable=False)
    normalized_search: Mapped[str] = mapped_column(Text, nullable=False)
    source_sheet: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_key: Mapped[str] = mapped_column(String(2000), nullable=False)
    fields: Mapped[dict] = mapped_column(JSON, nullable=False)
    mirror_key: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    edited_in_erp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())

    @declared_attr.directive
    def __table_args__(cls):
        if not hasattr(cls, "__tablename__"):
            return ()
        tab = cls.__mapper_args__["polymorphic_identity"]
        return (
            CheckConstraint(f"tab = '{tab}'", name=f"ck_{cls.__tablename__}_catalog"),
            ForeignKeyConstraint(["id", "tab", "equipment_model_id"],
                                 ["equipment_units.id", "equipment_units.catalog", "equipment_units.model_id"],
                                 name=f"fk_{cls.__tablename__}_owner", deferrable=True, initially="DEFERRED"),
            Index(f"ix_{cls.__tablename__}_sort", "sort_key", "id"),
            Index(f"ix_{cls.__tablename__}_model", "equipment_model_id"),
            *((ForeignKeyConstraint(["id"], ["equipment_instrument_bindings.unit_id"],
                                    name="fk_measuring_unit_canonical_instrument", deferrable=True,
                                    initially="DEFERRED"),) if tab == "ob_measuring" else ()),
        )


class EquipmentMachineRow(EquipmentRecordRow):
    __tablename__ = "equipment_machines"
    __mapper_args__ = {"polymorphic_identity": "ob", "concrete": True, "exclude_properties": ["type"]}
    # «Показывать в «Оборудовании»» (migration 0206): the machine is on the screen «Производство → Оборудование».
    show_in_equipment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    # «Кто налаживает» (owner 20.11.2026, migration 0213): «Сам оператор» ('operator', the default) or «Наладчик».
    setup_by: Mapped[str] = mapped_column(
        String(16), CheckConstraint("setup_by IN ('operator', 'technician')", name="ck_equipment_machines_setup_by"),
        nullable=False, default="operator", server_default="operator")


class EquipmentMeasuringRow(EquipmentRecordRow):
    __tablename__ = "equipment_measuring_units"
    __mapper_args__ = {"polymorphic_identity": "ob_measuring", "concrete": True, "exclude_properties": ["type"]}


@event.listens_for(EquipmentMeasuringRow, "before_update")
@event.listens_for(EquipmentMeasuringRow, "before_delete")
def _frozen_measuring_snapshot(_mapper, _connection, _target):
    raise ReferenceValidationError("Снимок старого каталога СИ неизменяем; используйте единый реестр СИ")


class EquipmentSupportRow(EquipmentRecordRow):
    __tablename__ = "equipment_support_units"
    __mapper_args__ = {"polymorphic_identity": "ob_support", "concrete": True, "exclude_properties": ["type"]}


class EquipmentApplicatorRow(EquipmentRecordRow):
    __tablename__ = "equipment_applicators"
    __mapper_args__ = {"polymorphic_identity": "ob_applicators", "concrete": True, "exclude_properties": ["type"]}


class EquipmentDieRow(EquipmentRecordRow):
    __tablename__ = "equipment_dies"
    __mapper_args__ = {"polymorphic_identity": "ob_dies", "concrete": True, "exclude_properties": ["type"]}


class EquipmentToolRow(EquipmentRecordRow):
    __tablename__ = "equipment_tools"
    __mapper_args__ = {"polymorphic_identity": "ob_tools", "concrete": True, "exclude_properties": ["type"]}


EQUIPMENT_ROWS = dict(zip(CATALOG_TABLES, (EquipmentMachineRow, EquipmentMeasuringRow, EquipmentSupportRow,
                                        EquipmentApplicatorRow, EquipmentDieRow, EquipmentToolRow)))
Base.registry.configure()


class EquipmentInstrumentBindingRow(Base):
    """A passport link, never verification evidence; unresolved instruments remain unbound."""
    __tablename__ = "equipment_instrument_bindings"
    __table_args__ = (ForeignKeyConstraint(["unit_id"], ["equipment_measuring_units.id"],
        name="fk_instrument_binding_measuring_unit", ondelete="RESTRICT", deferrable=True, initially="DEFERRED"),)
    unit_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("equipment_units.id", ondelete="RESTRICT"), primary_key=True)
    instrument_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"), unique=True, nullable=False)


# --- «Каждая вкладка «Базы данных» — своя таблица» (owner 28–29.10, 08.12.2026; migration 0251) ---

# The bases whose live records are registered in `reference_records`: every base but equipment (its own identity
# `equipment_units`, 0179/0180) and heat shrink / coverings (own tables and journal columns, 0183). Migration 0251 holds
# a literal copy; a new base widens the CHECK in a migration.
REGISTRY_TABS = tuple(tab.value for tab in TechOperationTab if tab not in (*EQUIPMENT_TABS, *MATERIAL_TABS[1:]))
REGISTRY_TAB_CHECK = "tab IN (" + ", ".join(f"'{tab}'" for tab in REGISTRY_TABS) + ")"


class ReferenceRecordRow(Base):
    """Which base owns each live record id — no fields. A record keeps its id when it moves between the bases (and,
    once a base has a table of its own, between the tables); the stock journal points here, so a move never breaks it."""
    __tablename__ = "reference_records"
    __table_args__ = (
        UniqueConstraint("id", "tab", name="uq_reference_records_owner"),
        CheckConstraint(REGISTRY_TAB_CHECK, name="ck_reference_records_tab"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tab: Mapped[str] = mapped_column(String(16), nullable=False)


class _ReferenceRecordRow(Base):
    """The table of one base (`RECORD_ROWS`; «Наконечники» first, 0252): `RECORD_TAB` names it. Its rows are registered in
    `reference_records` under that base — the deferred FK (id, tab) refuses an unregistered row at COMMIT."""
    __abstract__ = True
    RECORD_TAB: str
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tab: Mapped[str] = mapped_column(String(16), nullable=False)
    display_text: Mapped[str] = mapped_column(String(2000), nullable=False)
    normalized_search: Mapped[str] = mapped_column(Text, nullable=False)
    source_sheet: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_key: Mapped[str] = mapped_column(String(2000), nullable=False)
    fields: Mapped[dict] = mapped_column(JSON, nullable=False)
    mirror_key: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    edited_in_erp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())

    @declared_attr.directive
    def __table_args__(cls):
        name, tab = cls.__tablename__, cls.RECORD_TAB
        return (
            CheckConstraint(f"tab = '{tab}'", name=f"ck_{name}_tab"),
            ForeignKeyConstraint(["id", "tab"], ["reference_records.id", "reference_records.tab"],
                                 name=f"fk_{name}_owner", deferrable=True, initially="DEFERRED"),
            Index(f"ix_{name}_sort", "sort_key", "id"),
            *cls.extra_table_args(),
        )

    @classmethod
    def extra_table_args(cls) -> tuple:
        """The constraints of this base's own (a subclass adds them; its migration holds a literal copy)."""
        return ()


class LugRecordRow(_ReferenceRecordRow):
    """«Наконечники» (migration 0252): the БД.ТЕР contact card CHECKs hold here, as they did in `tech_operation_records`."""
    __tablename__ = "lug_records"
    RECORD_TAB = "lug"

    @classmethod
    def extra_table_args(cls) -> tuple:
        return tuple(CheckConstraint(sql, name=name).ddl_if(dialect=dialect) for dialect in ("sqlite", "postgresql")
                     for name, sql in terminal_card_checks(dialect, cls.__tablename__, other="").items())


class TerminalRecordRow(_ReferenceRecordRow):
    """«Терминалы» (migration 0253): the БД.ТЕР contact card CHECKs hold here, as they did in `tech_operation_records`."""
    __tablename__ = "terminal_records"
    RECORD_TAB = "ter"

    @classmethod
    def extra_table_args(cls) -> tuple:
        return tuple(CheckConstraint(sql, name=name).ddl_if(dialect=dialect) for dialect in ("sqlite", "postgresql")
                     for name, sql in terminal_card_checks(dialect, cls.__tablename__, other="").items())


class TerminalArticleKeyRow(Base):
    """«Одна деталь — одна действующая строка» of «Терминалы» and «Наконечники» together (coordinator 24.12.2026, migration 0276): the keys of the REEL and of
    the BAG article of every row (`technology.part_keys`), `live` — the row is not «в архиве». Two live rows never share a key, whatever the sign of a
    fraction: a card that writes neither article letter for letter would have none of them. A table of its own, because neither base sees the other, the
    archive is an entry of `reference_entries` and the articles stand inside the JSON `fields`. Kept by `_sync_terminal_keys` alone."""
    __tablename__ = "terminal_article_keys"
    __table_args__ = (
        CheckConstraint(f"length(key) BETWEEN {PART_KEY_MIN} AND {PART_KEY_MAX}", name="ck_terminal_article_keys_length"),
        Index("ux_terminal_article_keys_live", "key", unique=True, postgresql_where=text("live"), sqlite_where=text("live")),
        Index("ix_terminal_article_keys_key", "key"),
    )
    record_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("reference_records.id", name="fk_terminal_article_keys_record", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(PART_KEY_MAX), primary_key=True)
    live: Mapped[bool] = mapped_column(Boolean, nullable=False)


class CoaxConnectorRecordRow(_ReferenceRecordRow):
    """«Коаксиальные разъёмы» (migration 0254): no card CHECKs of their own — the shared table held none for them."""
    __tablename__ = "coax_connector_records"
    RECORD_TAB = "coax"


# Wires and cables (migration 0255): one table per cable base; no card CHECKs of their own (the shared table held none
# for them — the stored `cable_kind` went in 0165, the kind follows the base). Unrelated to the structured
# `hookup_wires` / `coax_cables` / `wire_gauges` (0089).
_LINES_NAMED = 10  # lines of the wires sheet a refused reload names
WIRE_UNIQUE = "uq_wire_records_mark_color"
WIRE_KEY_LENGTH = WIRE_KEY_MAX + 40  # a preview's key carries the id of its row (`_wire_keys`)


class WireRecordRow(_ReferenceRecordRow):
    """«Монтажные провода» — one row per colour: the database itself refuses a second row of one mark × colour (migration
    0284), an archived one counts too (the archive is an entry of `reference_entries`, no index sees it). The two keys
    are filled by `_wire_keys` alone, for every ORM writer; SQL past the ERP that changes «Марка» or «Цвет» fills them itself."""
    __tablename__ = "wire_records"
    RECORD_TAB = "prov"
    mark_twin_key: Mapped[str] = mapped_column(String(WIRE_KEY_LENGTH), nullable=False)
    color_key: Mapped[str] = mapped_column(String(WIRE_KEY_LENGTH), nullable=False, default="", server_default="")

    @classmethod
    def extra_table_args(cls) -> tuple:
        return (CheckConstraint("mark_twin_key <> ''", name="ck_wire_records_mark_twin_key"),
                UniqueConstraint("mark_twin_key", "color_key", name=WIRE_UNIQUE))


class CoaxCableRecordRow(_ReferenceRecordRow):
    """«Коаксиальные кабели» — the mark names are link keys of БД.КОАКС."""
    __tablename__ = "coax_cable_records"
    RECORD_TAB = "cab_coax"


class MultiCableRecordRow(_ReferenceRecordRow):
    """«Многожильные кабели»."""
    __tablename__ = "multi_cable_records"
    RECORD_TAB = "cab_multi"


class LanCableRecordRow(_ReferenceRecordRow):
    """«Кабели Ethernet»."""
    __tablename__ = "lan_cable_records"
    RECORD_TAB = "cab_lan"


# The СПР.КАБ diameter tables (migration 0256): «Диаметры коаксиальных кабелей» (D1–D3 by cable mark, read by the ETK
# generator) and «AWG» (AWG → Ø жилы / изоляции by mark, the wire-diameter fallback). No card CHECKs of their own.
# Unrelated to the structured `wire_gauges` (0089).
class CoaxDiaRecordRow(_ReferenceRecordRow):
    """«СПР.КАБ · коаксиал» — D1–D3 by cable mark."""
    __tablename__ = "coax_dia_records"
    RECORD_TAB = "kab_coax"


class AwgDiaRecordRow(_ReferenceRecordRow):
    """«СПР.КАБ · AWG» — AWG → Ø жилы and Ø изоляции by mark."""
    __tablename__ = "awg_dia_records"
    RECORD_TAB = "kab_awg"


class ConsumableRecordRow(_ReferenceRecordRow):
    """«Материалы» (БД.МАТ, migration 0260): its live rows — on screen «Расходники» (Группа «припой/флюс»), the others
    kept hidden. A live «Материалы» row is always unclassified, so the table has no group / status columns: the record
    reads them as `FIXED`. The rows 0183 handed to «Термоусадка» / «Оболочки» stay frozen in `tech_operation_records`
    (`material_archived`, outside the registry) — never this table's."""
    __tablename__ = "consumable_records"
    RECORD_TAB = "mat"
    FIXED = {"material_group": "other", "classification_status": "unknown"}


class TechOperationRecordRow(Base):
    __tablename__ = "tech_operation_records"
    __table_args__ = (
        Index("ix_tech_operation_records_tab_sort", "tab", "sort_key"),
        *(CheckConstraint(sql, name=name).ddl_if(dialect=dialect)
          for dialect in ("sqlite", "postgresql") for name, sql in terminal_card_checks(dialect).items()),
        CheckConstraint(TAB_CHECK, name="ck_tech_operation_records_tab"),
        CheckConstraint(OB_MODEL_CHECK, name="ck_tech_operation_records_ob_model"),
        Index("ix_tech_operation_records_equipment_model_id", "equipment_model_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    # The base of the record (`TechOperationTab`): «Наконечники» and each cable kind are bases of their own (0165).
    tab: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    display_text: Mapped[str] = mapped_column(String(2000), nullable=False)
    normalized_search: Mapped[str] = mapped_column(Text(), nullable=False)
    source_sheet: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_key: Mapped[str] = mapped_column(String(2000), nullable=False)
    fields: Mapped[dict] = mapped_column(JSON, nullable=False)
    mirror_key: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    edited_in_erp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    material_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    material_group: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    classification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    equipment_model_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("equipment_models.id", ondelete="RESTRICT", name="fk_tech_operation_records_equipment_model"),
        nullable=True)


class _MaterialRecordRow(Base):
    __abstract__ = True
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tab: Mapped[str] = mapped_column(String(16), nullable=False)
    display_text: Mapped[str] = mapped_column(String(2000), nullable=False)
    normalized_search: Mapped[str] = mapped_column(Text, nullable=False)
    source_sheet: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_key: Mapped[str] = mapped_column(String(2000), nullable=False)
    fields: Mapped[dict] = mapped_column(JSON, nullable=False)
    mirror_key: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    edited_in_erp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    equipment_model_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    material_group: Mapped[str] = mapped_column(String(32), nullable=False, default="other", server_default="other")
    classification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown", server_default="unknown")


class HeatShrinkRecordRow(_MaterialRecordRow):
    __tablename__ = "heat_shrink_records"
    __table_args__ = (
        CheckConstraint("tab = 'heat_shrink'", name="ck_heat_shrink_records_tab"),
        CheckConstraint("equipment_model_id IS NULL", name="ck_heat_shrink_records_model"),
        CheckConstraint("classification_status IN ('classified', 'unknown')", name="ck_heat_shrink_records_status"),
        CheckConstraint("material_group IN ('tut', 'ttk', 'other')", name="ck_heat_shrink_records_group"),
        Index("ix_heat_shrink_records_sort", "sort_key"),
    )


class CoveringRecordRow(_MaterialRecordRow):
    __tablename__ = "covering_records"
    __table_args__ = (
        CheckConstraint("tab = 'cov'", name="ck_covering_records_tab"),
        CheckConstraint("equipment_model_id IS NULL", name="ck_covering_records_model"),
        CheckConstraint("classification_status IN ('classified', 'unknown')", name="ck_covering_records_status"),
        CheckConstraint("material_group IN ('cambric', 'corrugated', 'braid', 'tape', 'other')", name="ck_covering_records_group"),
        Index("ix_covering_records_sort", "sort_key"),
    )


MATERIAL_ROWS = {"heat_shrink": HeatShrinkRecordRow, "cov": CoveringRecordRow}
# A registered base → the table of its own (a `_ReferenceRecordRow`); a base not moved yet stays in
# `tech_operation_records`. Every reader and writer of the repository goes through `_registry_owner`.
RECORD_ROWS: dict[str, type[_ReferenceRecordRow]] = {"ter": TerminalRecordRow, "lug": LugRecordRow,
                                                     "coax": CoaxConnectorRecordRow, "prov": WireRecordRow,
                                                     "cab_coax": CoaxCableRecordRow, "cab_multi": MultiCableRecordRow,
                                                     "cab_lan": LanCableRecordRow, "kab_coax": CoaxDiaRecordRow,
                                                     "kab_awg": AwgDiaRecordRow, "mat": ConsumableRecordRow}
# «Материалы» (0260): the live rows are `consumable_records`; the frozen 0183 archive (`material_archived`) stays in the
# shared table, unregistered — read by nobody but the reconciliation tools, never moved back.


def _registry_owner(tab: str) -> type:
    return RECORD_ROWS.get(tab, TechOperationRecordRow)


def _registered_tab(row) -> str | None:
    """The base `row` holds its id for in the registry; None — not a live record of a registered base (a БД.ОБ or
    material archive row, or a stale copy in a table its base has left)."""
    if isinstance(row, _ReferenceRecordRow):
        return row.tab
    if (row.tab in REGISTRY_TABS and not row.material_archived
            and _registry_owner(row.tab) is TechOperationRecordRow):
        return row.tab
    return None


def _changed(row, *names: str) -> bool:
    attrs = sa_inspect(row).attrs
    return any(name in attrs and attrs[name].history.has_changes() for name in names)


@event.listens_for(Session, "before_flush")
def _sync_record_registry(session: Session, _context, _instances) -> None:
    """Keeps `reference_records` in step with every ORM writer (the repository, a workflow, a fixture): a new live
    record is registered, a move updates its base, a delete or a freeze into the archive unregisters it. A move between
    tables writes the new row first (the registry follows it), then drops the old copy — that one no longer owns the id
    and leaves the registry as it is."""
    kinds = (TechOperationRecordRow, _ReferenceRecordRow)
    # Read the deleted set once: a mirror reload deletes thousands of rows, and each read builds a new set.
    deleted = session.deleted
    touched = [row for row in session.new if isinstance(row, kinds)]
    touched += [row for row in deleted if isinstance(row, kinds)]
    touched += [row for row in session.dirty if isinstance(row, kinds) and row not in deleted
                and _changed(row, "tab", "material_archived")]
    if not touched:
        return
    for row in touched:
        if (isinstance(row, TechOperationRecordRow) and row not in deleted and row.tab in RECORD_ROWS
                and not (row.tab == "mat" and row.material_archived)):
            # A base with a table of its own never gets a live row back in the shared table (it would be no one's
            # record); the frozen «Материалы» archive of 0183 is not a live row.
            raise ReferenceValidationError(
                f"Запись {row.id} базы {row.tab} хранится в таблице {RECORD_ROWS[row.tab].__tablename__}")
    with session.no_autoflush:
        ids = list({row.id for row in touched})
        owners = {}
        for start in range(0, len(ids), 500):
            owners.update((owner.id, owner) for owner in session.scalars(
                select(ReferenceRecordRow).where(ReferenceRecordRow.id.in_(ids[start:start + 500]))))
        claims: dict[UUID, set[str]] = {}
        for row in touched:
            tab = None if row in deleted else _registered_tab(row)
            if tab is not None:
                claims.setdefault(row.id, set()).add(tab)
        for identifier, tabs in claims.items():
            if len(tabs) > 1:
                raise ReferenceValidationError(f"Запись {identifier} не может быть сразу в базах {', '.join(sorted(tabs))}")
            tab, owner = next(iter(tabs)), owners.get(identifier)
            if owner is None:
                session.add(ReferenceRecordRow(id=identifier, tab=tab))
            elif owner.tab != tab:
                owner.tab = tab
        for row in touched:
            owner = owners.get(row.id)
            if row.id not in claims and owner is not None and owner not in deleted \
                    and type(row) is _registry_owner(owner.tab):
                session.delete(owner)


DRY_RUN = "references_dry_run"  # in `session.info`: what the session writes is rolled back (`SqlAlchemyTechOperationRepository.locking`)
_KEYS = TerminalArticleKeyRow.__table__


@event.listens_for(WireRecordRow, "before_insert")
@event.listens_for(WireRecordRow, "before_update")
def _wire_keys(_mapper, _connection, row: WireRecordRow) -> None:
    """The keys of the UNIQUE of «Монтажные провода» go with every write of a row, whoever writes it (the repository, a mirror
    reload, a script). A dry run stands in nobody's way (`locking`): a key it changes carries the row's id, so it is outside
    the UNIQUE and no real writer of the same wire waits for the preview to end."""
    mark, color = wire_row_keys(row.fields or {}, cable_mark(row))
    if not mark:
        raise ReferenceValidationError(NO_MARK_REASON)
    if (row.mark_twin_key, row.color_key) == (mark, color):
        return
    session = sa_inspect(row).session
    row.mark_twin_key, row.color_key = mark, f"{color}#{row.id}" if session is not None and session.info.get(DRY_RUN) else color


def wire_key_drift(session: Session) -> list[tuple[str, tuple[str, str], tuple[str, str]]]:
    """(the wire's mark, its stored keys, the ones it should have) where they differ: SQL past the ORM has changed «Марка» or
    «Цвет», and the UNIQUE lets a second row of that wire in — or `domain.wire_row_keys` has changed without a migration that
    fills the columns anew. Counted in every snapshot of `app.db_integrity`."""
    found = []
    for row in session.execute(select(WireRecordRow.fields, WireRecordRow.display_text, WireRecordRow.mark_twin_key, WireRecordRow.color_key)
                               .order_by(WireRecordRow.id)):
        fields = row.fields if isinstance(row.fields, dict) else {}
        mark = str(fields.get("Марка") or row.display_text or "").strip()  # `cables.cable_mark`
        if (stored := (row.mark_twin_key, row.color_key)) != (wanted := wire_row_keys(fields, mark)):
            found.append((mark, stored, wanted))
    return found


@event.listens_for(Session, "after_flush")
def _sync_terminal_keys(session: Session, _context) -> None:
    """Keeps `terminal_article_keys` in step with every ORM writer of a terminal, a lug or an archive entry (the repository, a workflow, a script, a fixture),
    in the same flush. A second live row of one part is refused here in words; two writers at once — by the index, the later one of them. Writes only what
    differs. After the flush: the registry row the keys point at is there, and the session's lists are still those of the flush.
    A dry run stands in nobody's way (`locking`): its new keys are written as if archived, outside the index — a load of the same parts would wait for them
    till the preview ends. Its own rows it tells apart by the archive itself (`_refuse_twin`)."""
    new, deleted = session.new, session.deleted
    written = {row.id: (row.tab, row.fields or {}) for row in (*new, *session.dirty) if isinstance(row, (TerminalRecordRow, LugRecordRow)) and row not in deleted
               and (row in new or _changed(row, "fields"))}
    dropped = {row.id for row in deleted if isinstance(row, (TerminalRecordRow, LugRecordRow))}
    shelf = {UUID(row.normalized_key) for row in (*new, *deleted) if isinstance(row, ReferenceEntryRow) and row.kind == ReferenceKind.RECORD_ARCHIVE.value}
    if not (written or dropped or shelf):
        return
    connection = session.connection()
    # «В архив» and «Вернуть» write the entry alone, a move between the two bases drops the old copy of a row that lives on: those rows are read
    rows = {**_terminal_rows(connection, (dropped | shelf) - set(written)), **written}
    if left := dropped - set(rows):
        connection.execute(delete(_KEYS).where(_KEYS.c.record_id.in_(left)))
    if not rows:
        return
    stored: dict[UUID, dict[str, bool]] = {record_id: {} for record_id in rows}
    for row in connection.execute(select(_KEYS).where(_KEYS.c.record_id.in_(rows))):
        stored[row.record_id][row.key] = row.live
    archived = {UUID(key) for key in connection.scalars(select(ReferenceEntryRow.normalized_key).where(
        ReferenceEntryRow.kind == ReferenceKind.RECORD_ARCHIVE.value, ReferenceEntryRow.normalized_key.in_([str(item).lower() for item in rows])))}
    wanted = {record_id: dict.fromkeys(terminal_parts(fields), record_id not in archived) for record_id, (_tab, fields) in rows.items()}
    if session.info.get(DRY_RUN):
        wanted = {record_id: {key: stored[record_id].get(key, False) for key in keys} for record_id, keys in wanted.items()}
    if wanted == stored:
        return
    claims: dict[str, UUID] = {}
    for record_id, keys in wanted.items():
        for key in (key for key, live in keys.items() if live):
            if key in claims:  # two rows of one flush
                raise TerminalTwinError(_twin(key, rows[record_id], rows[claims[key]], record_id=claims[key]))
            claims[key] = record_id
    fresh = sorted(key for key, record_id in claims.items() if not stored[record_id].get(key))
    taken = connection.execute(select(_KEYS.c.key, _KEYS.c.record_id).where(_KEYS.c.key.in_(fresh), _KEYS.c.live, _KEYS.c.record_id.not_in(rows))).first() \
        if fresh else None
    if taken is not None:
        raise TerminalTwinError(_twin(taken.key, rows[claims[taken.key]], _terminal_rows(connection, [taken.record_id]).get(taken.record_id), record_id=taken.record_id))
    gone = [(record_id, key) for record_id, keys in stored.items() for key in keys if key not in wanted[record_id]]
    turned = [(record_id, key) for record_id, keys in wanted.items() for key, live in keys.items() if stored[record_id].get(key, live) != live]
    added = [{"record_id": record_id, "key": key, "live": live} for record_id, keys in wanted.items() for key, live in keys.items() if key not in stored[record_id]]
    one = (_KEYS.c.record_id == bindparam("of_record"), _KEYS.c.key == bindparam("of_key"))
    if gone:
        connection.execute(delete(_KEYS).where(*one), [{"of_record": record_id, "of_key": key} for record_id, key in gone])
    try:  # by key: two writers of the same keys wait for each other in one order; what leaves the index first — one row to the archive, its twin back
        if turned:
            connection.execute(update(_KEYS).where(*one).values(live=bindparam("now_live")),
                               [{"of_record": record_id, "of_key": key, "now_live": live}
                                for live, key, record_id in sorted((wanted[record_id][key], key, record_id) for record_id, key in turned)])
        if added:
            connection.execute(insert(_KEYS), sorted(added, key=lambda item: item["key"]))
    except IntegrityError as error:
        said = str(error.orig)
        if not fresh or "ux_terminal_article_keys_live" not in said and "terminal_article_keys.key" not in said:
            raise
        lost = next((key for key in fresh if f"({key})" in said), fresh[0])  # PostgreSQL names the key: of several rows in one flush only its article is named
        raise TerminalTwinError(_twin(lost, rows[claims[lost]], None)) from error


def terminal_key_drift(session: Session) -> list[tuple[str, dict[str, bool], dict[str, bool]]]:
    """(the row's article, its stored keys, the ones it should have) of every terminal and lug where they differ, and of every record that has keys and no row:
    they hold a part nobody can write then. Not empty — somebody wrote or deleted a row past the ORM, or `technology.part_keys` has changed without a migration
    that fills the table anew. Counted in every snapshot of `app.db_integrity`."""
    archived = set(session.scalars(select(ReferenceEntryRow.normalized_key).where(ReferenceEntryRow.kind == ReferenceKind.RECORD_ARCHIVE.value)))
    stored: dict[UUID, dict[str, bool]] = {}
    for row in session.execute(select(_KEYS)):
        stored.setdefault(row.record_id, {})[row.key] = row.live
    found = []
    for model in (TerminalRecordRow, LugRecordRow):
        for row in session.execute(select(model.id, model.fields)):
            wanted = dict.fromkeys(terminal_parts(row.fields or {}), str(row.id).lower() not in archived)
            if (has := stored.pop(row.id, {})) != wanted:
                found.append((row_article(row.fields or {}) or str(row.id), has, wanted))
    return [*found, *((f"строки нет: {record_id}", has, {}) for record_id, has in stored.items())]


def archived_part_pairs(session: Session) -> list[tuple[str, str, bool]]:
    """(an archived row, another row of one of its parts, that one is live) by their articles: which of the two a card takes only the archive says. A live one
    beside it commands do leave (`_refuse_twin`) and hold (`part_twins`); a second archived one comes from an older base or from SQL past the ERP."""
    one, other = _KEYS.alias("one"), _KEYS.alias("other")
    found = set(session.execute(select(one.c.record_id, other.c.record_id, other.c.live).join(other, other.c.key == one.c.key).where(
        one.c.live.is_(False), other.c.record_id != one.c.record_id)).tuples())
    rows = _terminal_rows(session.connection(), {record_id for pair in found for record_id in pair[:2]})
    named = lambda record_id: row_article(rows.get(record_id, ("", {}))[1]) or str(record_id)  # noqa: E731
    return sorted({(named(first), named(second), live) for first, second, live in found if live or named(first) <= named(second)})


def _terminal_rows(connection, record_ids) -> dict[UUID, tuple[str, dict[str, str]]]:
    """Record id → (its base, its cells) of the terminals and lugs among these records, as the transaction has them now."""
    return {row.id: (row.tab, row.fields or {}) for model in (TerminalRecordRow, LugRecordRow)
            for row in connection.execute(select(model.id, model.tab, model.fields).where(model.id.in_(record_ids)))} if record_ids else {}


def _twin(key: str, written: tuple[str, dict[str, str]], there: tuple[str, dict[str, str]] | None, archived: str | None = None,
          record_id: UUID | None = None) -> TerminalTwin:
    """Whose part `key` of the row being `written` is already: of the row `there` — both (base, cells); None — no row to be seen."""
    cells = part_cells(written[1], {key})
    article, bag = next(iter(cells.values()), ""), "terArticle" not in cells
    if there is None:
        return TerminalTwin(article, bag)
    name, found = row_article(there[1]), part_cells(there[1], {key})
    in_bag = found.get("terArticleBag", "") if "terArticle" not in found else ""
    return TerminalTwin(article, bag, row=name or "без артикула", row_bag=in_bag if in_bag != name else "",
                        table="" if there[0] == written[0] else TERMINAL_TITLES[there[0]], archived=archived, record_id=record_id, tab=there[0])


class EquipmentOperationLinkRow(Base):
    """A БД.ОП cell («Машина» / «Инструмент» / «Апликаторы / модули») → the model it names; `position` — the piece of the
    cell (one cell may name several, split by «;» or a line break). The cell text is a display copy of the model."""
    __tablename__ = "equipment_operation_links"
    __table_args__ = (
        CheckConstraint("op_column IN ('Машина', 'Инструмент', 'Апликаторы / модули')", name="ck_equipment_operation_links_column"),
        CheckConstraint("position >= 0", name="ck_equipment_operation_links_position"),
        Index("ix_equipment_operation_links_model_id", "model_id"),
    )
    operation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tech_operation_records.id", ondelete="CASCADE"), primary_key=True)
    op_column: Mapped[str] = mapped_column(String(32), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("equipment_models.id", ondelete="RESTRICT"),
                                           nullable=False)


class EquipmentUnitLinkRow(Base):
    """A БД.ОБ unit → another unit: «tool» — the tool a matrix belongs to («Для инструмента» is its display copy, one per
    matrix); «serves» — a machine a compressor / chiller serves («Обслуживает»). The target is never deleted under it."""
    __tablename__ = "equipment_unit_links"
    __table_args__ = (
        CheckConstraint("kind IN ('tool', 'serves')", name="ck_equipment_unit_links_kind"),
        Index("ix_equipment_unit_links_target_id", "target_id"),
        Index("ux_equipment_unit_links_one_tool", "unit_id", unique=True,
              sqlite_where=text("kind = 'tool'"), postgresql_where=text("kind = 'tool'")),
    )
    unit_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("equipment_units.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    target_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("equipment_units.id", ondelete="RESTRICT"), primary_key=True)


class EquipmentTemplateToolRow(Base):
    """«Оборудование» rows of the operation-card templates (БД.ТК) → a model, filled by migration 0171 on a single
    match; `model_id` empty — not resolved (`candidates`: 0 — nothing matched, more — ambiguous), in the report.
    `position` — the row's index in the template's tooling, `tool_name` — its text then (a later edit of the template
    shows as a different name)."""
    __tablename__ = "equipment_template_tools"
    __table_args__ = (
        CheckConstraint("candidates >= 0", name="ck_equipment_template_tools_candidates"),
        Index("ix_equipment_template_tools_model_id", "model_id"),
    )
    template_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    tool_name: Mapped[str] = mapped_column(String(2000), nullable=False)
    inventory_number: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    model_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("equipment_models.id", ondelete="RESTRICT"), nullable=True)


@event.listens_for(TechOperationRecordRow, "before_insert")
def _unit_gets_a_model(_mapper, connection, row: TechOperationRecordRow) -> None:
    """Any БД.ОБ row inserted without a model (a writer past the repository: a workflow, a fixture) gets the one
    model of its name + article + maker, else one of its own — the CHECK of 0171 holds for every writer."""
    if row.tab != TechOperationTab.EQUIPMENT.value or row.equipment_model_id is not None:
        return
    from .equipment_identity import role_of, model_key, unit_attrs
    from .equipment import type_of
    name, article, maker = unit_attrs(row.fields or {})
    key = model_key(name, article, maker)
    models = EquipmentModelRow.__table__
    found = [model.id for model in connection.execute(select(models.c.id, models.c.name, models.c.article, models.c.maker))
             if key and model_key(model.name, model.article, model.maker) == key]
    if len(found) == 1:
        row.equipment_model_id = found[0]
        return
    row.equipment_model_id = uuid4()
    connection.execute(models.insert().values(id=row.equipment_model_id, name=name, article=article, maker=maker,
                                              role=role_of(name, type_of(row.fields or {})), role_confirmed=False))


class TechOperationSnapshotRow(Base):
    __tablename__ = "tech_operation_snapshots"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    record_count: Mapped[int] = mapped_column(Integer, nullable=False)


LOCK_WAIT = "5s"  # how long a reference writer waits for a record another command holds
BUSY_REASON = "Запись занята другой правкой или загрузкой — повторите через минуту. Ничего не записано"


def lock_busy(error: BaseException) -> bool:
    """The database refused a lock: not granted within `LOCK_WAIT` (55P03) or a circle of waits it broke (40P01)."""
    return getattr(getattr(error, "orig", None), "sqlstate", "") in ("55P03", "40P01")


# `session.info` key: this transaction changes what the ETK build resolves although it writes only archive bookkeeping
# (`reference_entries` of kind `record_archive`) — the ETK refresh trigger (workflows/etk_refresh.py) queues a request.
ETK_REFRESH_FLAG = "references:etk-refresh"
_KINDS = {kind.value: kind for kind in ReferenceKind}


_SHOWN_MAPS = frozenset(kind.value for kind in MAP_KINDS)


class MapsChangedError(IntegrityError):
    """An entry this command changes or removes was changed or removed by somebody since it was read. An `IntegrityError`,
    what such a race ended in before (the index refused the rewritten key): whoever answers 409 to that one does to this."""

    def __init__(self, changes) -> None:
        self.changes = tuple(changes)
        super().__init__(str(self), None, ValueError("reference_entries"))

    def __str__(self) -> str:
        if all(change.kind in _SHOWN_MAPS for change in self.changes):
            return maps_changed_words(self.changes)
        return "Эту же настройку справочника только что изменили — ничего не записано, обновите страницу и повторите"


class WireTwinError(IntegrityError):
    """The UNIQUE of «Монтажные провода» refused a second row of one mark × colour that the lock of the mark let through: the
    words of the usual refusal. An `IntegrityError`, so whoever answers 409 to a lost race does to this."""

    def __init__(self, record: TechOperationRecord, error: IntegrityError) -> None:
        self.words = f"{wire_taken_words(cable_mark(record), record.fields)}. Ничего не записано — обновите список и повторите"
        super().__init__(error.statement, error.params, error.orig)

    def __str__(self) -> str:
        return self.words


def _is_wire_twin(error: IntegrityError) -> bool:
    said = str(error.orig)
    return WIRE_UNIQUE in said or "wire_records.mark_twin_key, wire_records.color_key" in said


class SqlAlchemyReferenceRepository:
    def __init__(self, session: Session):
        self.session = session
        self._read: dict[UUID, ReferenceEntry] | None = None  # what the last `list` gave — the base `replace` compares with
    def list(self) -> list[ReferenceEntry]:
        """Every entry of a kind this release knows. A kind it does not know (a later release wrote it, then the server
        was rolled back) is skipped with a log line instead of failing every reader of the maps (L15b)."""
        rows = self.session.scalars(select(ReferenceEntryRow).order_by(ReferenceEntryRow.kind, ReferenceEntryRow.position, ReferenceEntryRow.id))
        entries, unknown = [], set()
        for row in rows:
            kind = _KINDS.get(row.kind)
            if kind is None:
                unknown.add(row.kind)
                continue
            entries.append(ReferenceEntry(row.id, kind, row.key, row.normalized_key, row.value, row.position))
        if unknown:
            _log.warning("reference_entries: skipped entries of unknown kind %s", ", ".join(sorted(unknown)))
        self._read = {entry.id: entry for entry in entries}
        return entries
    def add(self, entry: ReferenceEntry, *, refresh: bool = False) -> None:
        """One entry, the others untouched (the unique index refuses a second one of the same kind and key). `refresh` —
        the entry changes what the ETK build resolves: the refresh trigger queues a request."""
        if refresh:
            self.session.info[ETK_REFRESH_FLAG] = True
        self.session.add(ReferenceEntryRow(
            id=entry.id, kind=entry.kind.value, key=entry.key, normalized_key=entry.normalized_key,
            value=entry.value, position=entry.position))
        self.session.flush()

    def archived_reason(self, record_id) -> str | None:
        """The archive reason of one record — its own entry, read now (one indexed row); None — not archived."""
        return self.session.scalar(select(ReferenceEntryRow.value).where(
            ReferenceEntryRow.kind == ReferenceKind.RECORD_ARCHIVE.value,
            ReferenceEntryRow.normalized_key == str(record_id).lower()))

    def discard(self, kind: ReferenceKind, normalized_key: str, *, refresh: bool = False) -> bool:
        """Through the ORM, so the session's flush listeners see the removal (the ETK refresh trigger, as for `add`)."""
        if refresh:
            self.session.info[ETK_REFRESH_FLAG] = True
        rows = list(self.session.scalars(select(ReferenceEntryRow).where(
            ReferenceEntryRow.kind == kind.value, ReferenceEntryRow.normalized_key == normalized_key)))
        for row in rows:
            self.session.delete(row)
        self.session.flush()
        return bool(rows)

    def replace(self, entries: tuple[ReferenceEntry, ...]) -> None:
        """Makes the maps what `entries` say — writes only the DIFFERENCE to what this unit of work read last (`list`):
        an entry somebody added since (a supplier a purchase learned, a column view) is not known here and stays; the
        same entries write nothing. An entry this command changes or removes must still be the one it read: its row is
        locked and compared, and when somebody changed or removed it since — `MapsChangedError` (409), nothing written.
        Only the place of a row changes — nobody's work is lost, no conflict. A second entry of one key is refused by the
        unique index, as before.
        Never the archive of operations: that kind has its own `add` / `discard` (a list read earlier must not erase or
        resurrect an entry archived since); nor the archive of records of the bases (`RECORD_ARCHIVE`), for the same
        reason; nor an entry of a kind this release does not know (`list` leaves it out)."""
        own = (ReferenceKind.OPERATION_ARCHIVE, ReferenceKind.RECORD_ARCHIVE)
        if self._read is None:
            self.list()
        known = {entry_id: entry for entry_id, entry in self._read.items() if entry.kind not in own}
        wanted = [entry for entry in entries if entry.kind not in own]
        given = {entry.id for entry in wanted}
        gone = {(entry.kind, entry.normalized_key): entry for entry in known.values() if entry.id not in given}
        # a caller that builds its entries anew gives the row of a key a new id: it is the same row
        wanted = [entry if entry.id in known or (same := gone.pop((entry.kind, entry.normalized_key), None)) is None
                  else replace(entry, id=same.id) for entry in wanted]
        changed = [entry for entry in wanted if entry.id in known and known[entry.id] != entry]
        fresh = [entry for entry in wanted if entry.id not in known]
        if ids := [*(entry.id for entry in gone.values()), *(entry.id for entry in changed)]:
            rows = {row.id: row for row in self.session.scalars(
                select(ReferenceEntryRow).where(ReferenceEntryRow.id.in_(ids)).order_by(ReferenceEntryRow.id)
                .with_for_update().execution_options(populate_existing=True))}
            lost = []
            for entry_id, now in [*((entry.id, None) for entry in gone.values()), *((entry.id, entry) for entry in changed)]:
                was, row = known[entry_id], rows.get(entry_id)
                if now is not None and (now.key, now.value) == (was.key, was.value):
                    if row is not None:
                        row.position = now.position
                elif row is None or (row.key, row.value) != (was.key, was.value):
                    lost.append(MapChange(was.kind.value, was.key, was.value, None if row is None else row.value))
                elif now is None:
                    self.session.delete(row)
                else:
                    row.key, row.normalized_key, row.value, row.position = now.key, now.normalized_key, now.value, now.position
            if lost:
                raise MapsChangedError(lost)
            self.session.flush()  # a removed key goes before the one that takes it
        self.session.add_all(ReferenceEntryRow(
            id=entry.id, kind=entry.kind.value, key=entry.key, normalized_key=entry.normalized_key,
            value=entry.value, position=entry.position,
        ) for entry in fresh)
        self.session.flush()
        self._read = {entry.id: entry for entry in (*wanted, *(item for item in self._read.values() if item.kind in own))}


_STABLE_TABS = (*CATALOG_TABLES, TechOperationTab.OPERATION.value, *(tab.value for tab in MATERIAL_TABS))
_RECORD_COLUMNS = ("id", "tab", "display_text", "normalized_search", "source_sheet", "sort_key", "fields",
                   "mirror_key", "edited_in_erp", "equipment_model_id", "material_group", "classification_status")


def _link_column(tab: str) -> str:
    """The stock-journal column that points at a record of `tab` (equipment has `equipment_unit_id`, set apart)."""
    return {"heat_shrink": "heat_shrink_id", "cov": "covering_id"}.get(tab, "record_id")


def _write_row(row, record: TechOperationRecord, edited_in_erp: bool) -> None:
    for name in _RECORD_COLUMNS:
        if name not in ("id", "equipment_model_id") and hasattr(type(row), name):
            setattr(row, name, record.tab.value if name == "tab" else getattr(record, name))
    row.edited_in_erp = edited_in_erp


def _fixed(row, name: str, default=""):
    """A record column the table of `row` does not store: its constant there (`ConsumableRecordRow.FIXED`) or `default`."""
    return getattr(row, "FIXED", {}).get(name, default)


def _union_column(row, name: str):
    if hasattr(row, name):
        return getattr(row, name)
    if name == "equipment_model_id":
        return null().cast(Uuid(as_uuid=True)).label(name)
    return literal(_fixed(row, name)).label(name)


# Every table a list of records reads, by name. The order matters (`open_tables`): PostgreSQL opens the tables of a UNION
# one after another as they are written, and a production script locks the tables it writes by name too.
_UNION_ROWS = tuple(sorted({TechOperationRecordRow, *EQUIPMENT_ROWS.values(), *MATERIAL_ROWS.values(), *RECORD_ROWS.values()},
                           key=lambda row: row.__tablename__))


def _record_union():
    return union_all(*(
        select(*(getattr(row, name) for name in _RECORD_COLUMNS)).where(row.tab != "ob", row.material_archived.is_(False))
        if row is TechOperationRecordRow else select(*(_union_column(row, name) for name in _RECORD_COLUMNS))
        for row in _UNION_ROWS)).subquery("live_reference_records")


def _natural_key(tab: str, fields: dict) -> str:
    if tab in {item.value for item in MATERIAL_TABS}:
        return ""  # Names and articles are not evidence that two material identities may be merged.
    key = "Инв. номер" if tab in CATALOG_TABLES else "opNumber"
    return "".join(str(fields.get(key) or "").split()).casefold()


def _match_stable(records, rows):
    """Match UUID, then unambiguous provenance, then unambiguous inventory across the entire family."""
    free = {row.id: row for row in rows}
    result = {}
    for index, record in enumerate(records):
        if record.tab.value in _STABLE_TABS and record.id in free:
            result[index] = free.pop(record.id)
    for key_of in (lambda r: r.mirror_key, lambda r: _natural_key(getattr(r.tab, "value", r.tab), r.fields)):
        given, stored = {}, {}
        for index, record in enumerate(records):
            if index not in result and record.tab.value in _STABLE_TABS and (key := key_of(record)):
                given.setdefault((family_root(record.tab).value, key), []).append(index)
        for row in free.values():
            if key := key_of(row):
                stored.setdefault((family_root(TechOperationTab(row.tab)).value, key), []).append(row)
        for key, indexes in given.items():
            candidates = stored.get(key, [])
            if key[0] == "ob" and candidates and (len(indexes) != 1 or len(candidates) != 1):
                raise ReferenceValidationError("Неоднозначная идентичность оборудования " + str(key[1]) +
                                               ": " + ", ".join(str(row.id) for row in candidates))
            if len(indexes) == len(candidates) == 1:
                result[indexes[0]] = free.pop(candidates[0].id)
    return result


_TAB_VALUES = frozenset(tab.value for tab in TechOperationTab)


class SqlAlchemyTechOperationRepository:
    def __init__(self, session: Session): self.session = session

    _opened = False

    def open_tables(self) -> None:
        """Every table of the bases (`_UNION_ROWS`), opened by name in one statement (ACCESS SHARE — what `list` itself takes)
        before the command reads its first record, takes a registry row or an identity lock. A production script locks
        whole base tables one by one and then writes through the same commands: whoever held one table, a row or an
        identity while waiting for another table would be waited for in turn. Once per unit of work."""
        if self._opened or self.session.get_bind().dialect.name != "postgresql":
            return
        self.session.execute(text(f"LOCK TABLE {', '.join(row.__tablename__ for row in _UNION_ROWS)} IN ACCESS SHARE MODE"))
        self._opened = True

    def lock_identity(self, scope: str, key: str) -> None:
        self.lock_identities(scope, [key])

    def lock_identities(self, scope: str, keys) -> None:
        """A transaction-scoped lock on one record identity (REFA-01: a double «Сохранить запись»): PostgreSQL — an
        advisory lock held until commit / rollback; SQLite (tests, preview) has one writer at a time — nothing to take.
        Any other database fails loudly rather than write without it. Several keys — in the order given, one statement.
        A dry run of a load takes none (`locking`): what it writes is rolled back, a real load must not wait for it."""
        dialect = self.session.get_bind().dialect.name
        if dialect == "sqlite" or not self.locking:
            return
        if dialect != "postgresql":
            raise RuntimeError(f"Блокировка записи справочника не умеет работать с базой {dialect}")
        self.open_tables()
        self.session.execute(text("SELECT pg_advisory_xact_lock(key) FROM unnest(CAST(:keys AS bigint[])) AS key"),
                             {"keys": [lock_key("references-identity", f"{scope}:{key}") for key in keys]})

    @staticmethod
    def _domain(row) -> TechOperationRecord:
        return TechOperationRecord(row.id, TechOperationTab(row.tab), row.display_text, row.normalized_search,
                                   row.source_sheet, row.sort_key, row.fields, row.mirror_key, row.edited_in_erp,
                                   getattr(row, "equipment_model_id", None),
                                   getattr(row, "material_group", None) or _fixed(row, "material_group"),
                                   getattr(row, "classification_status", None) or _fixed(row, "classification_status"))

    def list(self, *, tab: TechOperationTab | Sequence[TechOperationTab] | None, query: str, limit: int):
        """One global UNION ordering and limit, excluding frozen equipment and material archives."""
        rows = _record_union()
        statement = select(rows)
        if isinstance(tab, TechOperationTab):
            statement = statement.where(rows.c.tab == tab.value)
        elif tab is not None:
            statement = statement.where(rows.c.tab.in_([item.value for item in tab]))
        by_tab = (rows.c.tab,) if tab is None else ()
        statement = statement.order_by(*by_tab, rows.c.sort_key, rows.c.id)
        words = search_words(query)
        # Without a tab and a query the SQL limit stays (no full in-memory read); a query already scans every row.
        includes_equipment = bool(words) if tab is None else (
            tab in EQUIPMENT_TABS if isinstance(tab, TechOperationTab) else any(item in EQUIPMENT_TABS for item in tab))
        if includes_equipment:
            def order(row):
                if row.tab in CATALOG_TABLES:
                    number = equipment_field(row.fields, INV_KEY, "inventoryNumber") or row.display_text
                    parts = re.split(r"(\d+)", "".join(number.split()).casefold())
                    key = tuple((1, int(part)) if part.isdecimal() else (0, part) for part in parts)
                else:
                    key = ((0, row.sort_key),)
                return (row.tab if tab is None else "", key, row.id)

            # Old mirror positions/names are not inventory order. Sort the whole live union before limiting,
            # including when a query spans catalogs; non-equipment tabs keep their stored ordering.
            ordered = sorted(self.session.execute(statement), key=order)
            found = search_rows(ordered, lambda row: (row.display_text, *(row.fields or {}).values()),
                                words, limit, extra=lambda row: (row.normalized_search,)) if words else ordered[:limit]
            return [self._domain(row) for row in found]
        if not words:
            return [self._domain(row) for row in self.session.execute(statement.limit(limit))]
        found = search_rows(self.session.execute(statement), lambda row: (row.display_text, *(row.fields or {}).values()),
                            words, limit, extra=lambda row: (row.normalized_search,))
        return [self._domain(row) for row in found]

    def counts(self):
        rows = _record_union()
        return {TechOperationTab(tab): count for tab, count in self.session.execute(
            select(rows.c.tab, func.count()).group_by(rows.c.tab))}

    def _row(self, record_id):
        unit = self.session.get(EquipmentUnitRow, record_id)
        if unit is not None:
            return self.session.get(EQUIPMENT_ROWS[unit.catalog], record_id)
        owner = self.session.get(ReferenceRecordRow, record_id)
        if owner is not None:
            return self.session.get(_registry_owner(owner.tab), record_id)
        for model in MATERIAL_ROWS.values():
            material = self.session.get(model, record_id)
            if material is not None:
                return material
        return None

    def get(self, record_id):
        row = self._row(record_id)
        return None if row is None else self._domain(row)

    @property
    def locking(self) -> bool:
        """A dry run of a load sets False: it writes nothing that stays, so nobody has to wait for it. Kept on the session: `_sync_terminal_keys` asks it too."""
        return not self.session.info.get(DRY_RUN, False)

    @locking.setter
    def locking(self, value: bool) -> None:
        self.session.info[DRY_RUN] = not value

    @property
    def locks(self) -> bool:
        return self.locking and self.session.get_bind().dialect.name == "postgresql"

    def hold(self, record_ids) -> None:
        """«В архив» and the writers of a record serialise on its registry row until the transaction ends; the second
        one reads the archive state the first committed. ONE statement for every row the command will write, in id order:
        no two commands wait on each other in a circle. Not granted within `LOCK_WAIT` — «запись занята» (409,
        `lock_busy`), not a hang; the limit holds for the rest of the transaction.

        PostgreSQL `FOR NO KEY UPDATE` (`key_share=True`): it conflicts with another holder and with the row's delete (a
        mirror reload takes `FOR UPDATE`), but not with `FOR KEY SHARE` — the lock a foreign-key check of an unrelated
        insert takes (a stock link, a journal row pointing at the record), so those never wait on it; the archive state is
        not a key, so nothing else needs to be excluded. SQLite has one writer. Only reference writers take it — no
        stock, ETK or production path.

        «Термоусадка» and «Оболочки» have no registry row: their own row is taken, the same way, after the registry ones."""
        ids = {item for item in ([record_ids] if isinstance(record_ids, UUID) else record_ids)}
        if not ids or not self.locks:
            return
        self.session.flush()
        self.open_tables()
        self.wait_briefly()
        left = ids - set(self.session.scalars(select(ReferenceRecordRow.id).where(ReferenceRecordRow.id.in_(ids))
                                              .order_by(ReferenceRecordRow.id).with_for_update(key_share=True)))
        for model in MATERIAL_ROWS.values() if left else ():
            self.session.execute(select(model.id).where(model.id.in_(left)).order_by(model.id).with_for_update(key_share=True)).all()
        # What this session read of the records before the lock may be older than what the last holder committed: the next
        # read goes to the database (a cached row would write its stale cells back over the other writer's).
        for record_id in ids:
            for model in (ReferenceRecordRow, *RECORD_ROWS.values(), *MATERIAL_ROWS.values()):
                loaded = self.session.identity_map.get(identity_key(model, (record_id,)))
                if loaded is not None:
                    self.session.expire(loaded)
        for loaded in list(self.session.identity_map.values()):  # the structure of a held mark, the same way
            if isinstance(loaded, HookupWireRow):
                self.session.expire(loaded)

    def wait_briefly(self) -> None:
        """Every later lock of this transaction is waited for at most `LOCK_WAIT`, then «запись занята»."""
        self.session.execute(text("SELECT set_config('lock_timeout', :wait, true)"), {"wait": LOCK_WAIT})

    def tabs_of(self, record_ids) -> dict:
        """Record id → its base: the registry, and «Термоусадка» / «Оболочки», which have no registry row."""
        ids = list(record_ids)
        if not ids:
            return {}
        return {row.id: TechOperationTab(row.tab) for owner in (ReferenceRecordRow, *MATERIAL_ROWS.values())
                for row in self.session.execute(select(owner.id, owner.tab).where(owner.id.in_(ids)))}

    def _delete_row(self, row):
        if row.tab in {tab.value for tab in MATERIAL_TABS}:
            # SQLite test databases need not have FK enforcement; retain the journal either way.
            target = _link_column(row.tab)
            for link in self.session.scalars(select(ReferenceStockLinkRow).where(
                    getattr(ReferenceStockLinkRow, target) == row.id)):
                setattr(link, target, None)
        self.session.delete(row)
        if row.tab in CATALOG_TABLES:
            self.session.delete(self.session.get(EquipmentUnitRow, row.id))

    def delete(self, record_id):
        from . import equipment_identity as identity
        row = self._row(record_id)
        if row is None:
            return
        if row.tab == "ob_measuring":
            raise ReferenceValidationError("СИ хранится в едином реестре; удалять старый экземпляр нельзя")
        if row.tab in _STABLE_TABS:
            identity.check_deletable(self.session, {row.id})
            identity.forget(self.session, {row.id})
        self._delete_row(row)
        self.session.flush()
        identity.prune_models(self.session)

    def deleted_mirror_records(self, records):
        """Deletion audit survives physical deletion and the equipment catalog cutover.

        Stable rows compete with live rows using the loader's matching precedence. Repeated
        deletions of the same source row are one tombstone; an explicitly restored live row wins.
        Ordinary rows use source identity, which survives edits and moves between family tabs.
        """
        def identity_key(row):
            tab = TechOperationTab(row.tab)
            return (family_root(tab), row.mirror_key,
                    "" if row.mirror_key else _natural_key(tab.value, row.fields) or str(row.id))

        mirrors, history = set(), {}
        for details in self.session.scalars(select(AuditEventRow.details).where(
                AuditEventRow.event_type == "references.record_deleted").order_by(
                    AuditEventRow.occurred_at, AuditEventRow.id)):
            # Other deletions share the event type (e.g. marks without "tab"): not reference records, skip them.
            if not isinstance(details, dict) or details.get("tab") not in _TAB_VALUES:
                continue
            tab = TechOperationTab(details["tab"])
            if tab.value in _STABLE_TABS:
                row = TechOperationRecord(
                    id=UUID(details["record_id"]), tab=tab, display_text=details["display_text"],
                    normalized_search="", source_sheet=details["source_sheet"], sort_key=details["sort_key"],
                    fields=details["fields"], mirror_key=details.get("mirror_key", ""),
                )
                history[identity_key(row)] = row
            elif key := details.get("mirror_key"):
                mirrors.add((family_root(tab), key))
        live_records = _record_union()
        live = list(self.session.execute(select(live_records).where(live_records.c.tab.in_(_STABLE_TABS))))
        for row in live:
            history.pop(identity_key(row), None)
        dead_ids = {row.id for row in history.values()} - {row.id for row in live}
        matched = _match_stable(records, [*history.values(), *live])
        return tuple(record for index, record in enumerate(records)
                     if (index in matched and matched[index].id in dead_ids) or
                     (record.tab.value not in _STABLE_TABS and (family_root(record.tab), record.mirror_key) in mirrors))

    def _refuse_twin(self, record, before) -> None:
        """A terminal that takes a part it did not have: the live row that has it refuses it before anything is written. An archived one refuses a new row
        only (`before` None) — the person returns that one instead of a second; a row that is there may take a part only the archive has (coordinator
        24.12.2026): nobody adds a row, a card takes the live one, and neither can the archived one be returned nor the live one follow it
        into the archive (`part_twins`). Whoever writes past this, the index still refuses a second live one (`_sync_terminal_keys`)."""
        known, reel = terminal_parts(before or {}), part_keys(TerminalRecord.from_fields(record.fields).article)
        fresh = [key for key in terminal_parts(record.fields) if key not in known]
        others = self.session.execute(select(_KEYS.c.key, _KEYS.c.record_id).where(_KEYS.c.key.in_(fresh), _KEYS.c.record_id != record.id)).all() if fresh else ()
        # not by `live`: a dry run keeps its own rows outside the index
        reasons = {UUID(entry.normalized_key): entry.value for entry in self.session.execute(select(ReferenceEntryRow.normalized_key, ReferenceEntryRow.value).where(
            ReferenceEntryRow.kind == ReferenceKind.RECORD_ARCHIVE.value, ReferenceEntryRow.normalized_key.in_([str(other.record_id).lower() for other in others])))} \
            if others else {}
        if before is not None:
            others = [other for other in others if other.record_id not in reasons]
        if others:  # a live row first, then the REEL article of the written one
            found = min(others, key=lambda other: (other.record_id in reasons, other.key not in reel, other.key))
            there = _terminal_rows(self.session.connection(), [found.record_id]).get(found.record_id)
            raise TerminalTwinError(_twin(found.key, (record.tab.value, record.fields), there, reasons.get(found.record_id), found.record_id))

    def part_twins(self, record, *, live: bool) -> dict[UUID, set[str]]:
        """The other rows, live or archived, that have a part of `record` → the `part_keys` they share with it. Asked by the archive commands."""
        shared: dict[UUID, set[str]] = {}
        for record_id, key in self.session.execute(select(_KEYS.c.record_id, _KEYS.c.key).where(
                _KEYS.c.key.in_(terminal_parts(record.fields)), _KEYS.c.live.is_(live), _KEYS.c.record_id != record.id).order_by(_KEYS.c.record_id)):
            shared.setdefault(record_id, set()).add(key)
        return shared

    def _put(self, record, *, row=None):
        from . import equipment_identity as identity
        if (record.tab == TechOperationTab.MEASURING or (row is not None and row.tab == "ob_measuring")
                or (record.tab in EQUIPMENT_TABS and equipment_tab(record.fields) == TechOperationTab.MEASURING)):
            raise ReferenceValidationError("СИ хранится в едином реестре; используйте карточку СИ")
        if record.tab in MATERIAL_TABS:
            return self._put_material(record, row)
        if record.tab in EQUIPMENT_TABS:
            # A storage move keeps both UUIDs and all relations. Fields are not renamed by this path.
            tab = equipment_tab(record.fields)
            binding = self.session.get(EquipmentInstrumentBindingRow, record.id)
            if binding is not None:
                if tab != TechOperationTab.MEASURING:
                    raise ReferenceValidationError("Сначала снимите связь с реестром средств измерений")
                if row is not None and any(record.fields.get(key) != row.fields.get(key)
                                           for key in ("Заводской номер", "Серийный номер", "Поверка", "Дата поверки")):
                    raise ReferenceValidationError("Паспортные данные связанного СИ меняются в реестре средств измерений")
            if row is not None and row.tab not in CATALOG_TABLES:
                raise ReferenceValidationError("Нельзя превращать запись другой базы в оборудование")
            model_id = (row.equipment_model_id if row is not None else record.equipment_model_id)
            if model_id is None:
                model_id = identity.ModelAssigner(self.session).model_for(record.fields)
            model = self.session.get(EquipmentModelRow, model_id)
            tab = equipment_tab(record.fields, role=model.role if model and model.role_confirmed else "")
            unit = self.session.get(EquipmentUnitRow, record.id)
            if unit is None:
                unit = EquipmentUnitRow(id=record.id, model_id=model_id, catalog=tab.value)
                self.session.add(unit)
            if row is not None and row.tab != tab.value:
                self.session.delete(row)
                self.session.flush()
                row = None
            unit.catalog, unit.model_id = tab.value, model_id
            for catalog in CATALOG_TABLES:
                setattr(unit, f"{catalog}_id", record.id if catalog == tab.value else None)
            if row is None:
                row = EQUIPMENT_ROWS[tab.value](id=record.id)
                self.session.add(row)
            row.equipment_model_id = model_id
            record = replace(record, tab=tab, equipment_model_id=model_id)
        else:
            if row is not None and row.tab in CATALOG_TABLES:
                raise ReferenceValidationError("Нельзя превращать оборудование в запись другой базы")
            model = _registry_owner(record.tab.value)
            if row is not None and not isinstance(row, model):
                return self._move(row, model, record)
            if row is None:
                row = model(id=record.id)
                self.session.add(row)
            if hasattr(row, "equipment_model_id"):
                row.equipment_model_id = None
        _write_row(row, record, record.edited_in_erp)
        return row

    def _put_material(self, record, row):
        record = prepare_material(record, current_tab=row.tab if row is not None else None,
                                  previous=row.fields if row is not None else None)
        model = MATERIAL_ROWS.get(record.tab.value) or _registry_owner(record.tab.value)
        if row is not None and row.tab != record.tab.value:
            return self._move(row, model, record)
        target = model(id=record.id) if row is None else row
        if hasattr(target, "equipment_model_id"):
            target.equipment_model_id = None
        _write_row(target, record, record.edited_in_erp)
        if row is None:
            self.session.add(target)
        return target

    def _move(self, row, model, record):
        """The record goes to the table of another base under the same id: the new row is written first (the registry
        follows it), the journal is retargeted when the base keeps its links in another column, then the old row is
        deleted. A live «Материалы» row moves out of `consumable_records` like any other (0260); the frozen 0183
        archive in the shared table is never a source — `_row` finds no archived row (unregistered)."""
        target = model(id=record.id)
        if hasattr(target, "equipment_model_id"):
            target.equipment_model_id = None
        _write_row(target, record, record.edited_in_erp)
        self.session.add(target)
        self.session.flush()
        old_key, new_key = _link_column(row.tab), _link_column(target.tab)
        if old_key != new_key:
            for link in self.session.scalars(select(ReferenceStockLinkRow).where(
                    getattr(ReferenceStockLinkRow, old_key) == row.id)):
                setattr(link, old_key, None)
                setattr(link, new_key, row.id)
                link.record_tab = target.tab
            self.session.flush()
        self.session.delete(row)
        self.session.flush()
        return target

    def save(self, record):
        from . import equipment_identity as identity
        row = self._row(record.id)
        before = None if row is None else (dict(row.fields or {}), row.display_text)
        if record.tab in EQUIPMENT_TABS:
            from .equipment import DuplicateInventoryError, prepare_inventory
            others = [(item.id, item.fields) for item in self.session.scalars(select(EquipmentRecordRow))]
            try:
                fields = prepare_inventory(dict(record.fields), others, self_id=record.id, creating=row is None,
                                           previous=before[0] if before else None)
            except DuplicateInventoryError as error:
                raise ReferenceValidationError(str(error)) from error
            if fields != record.fields:
                search = " ".join(f"{record.display_text} {' '.join(fields.values())}".casefold().split())
                record = replace(record, fields=fields, normalized_search=search)
        if record.tab == TechOperationTab.OPERATION:
            identity.check_operation_cells(self.session, record.fields, before[0] if before else None)
        if record.tab in TERMINAL_TABS:
            self._refuse_twin(record, before[0] if before else None)
        if record.tab == TechOperationTab.WIRE:
            return self._save_wire(record, row)
        row = self._put(record, row=row)
        if record.tab in TERMINAL_TABS:
            self.session.flush()  # the keys go with their row: a part another writer has just taken refuses this row, not the commit
        if row.tab in _STABLE_TABS:
            identity.after_save(self.session, row, before[0] if before else None, before[1] if before else "")

    def _save_wire(self, record, row) -> None:
        """Written at once, one row after another: a wire that leaves a colour and one that takes it may be of one load, and of
        two writers of one mark × colour the later is told here, with its row, not at the commit."""
        self.session.flush()
        try:
            self._put(record, row=row)
            self.session.flush()
        except IntegrityError as error:
            if not _is_wire_twin(error):
                raise
            raise WireTwinError(record, error) from error

    def replace(self, records, *, schema_version, source_updated_at, imported_at, keep_tabs=(), preserve_erp_edits=False,
                keep_mirror_keys=frozenset(), deleted=(), sheet_rows=MappingProxyType({})) -> SnapshotSkips:
        """`deleted` — the rows of the mirror whose record was deleted in ERP (`deleted_mirror_records`), not among `records`; `keep_mirror_keys` — their keys;
        `sheet_rows` — a wire's id → its row of the sheet, to name it."""
        from . import equipment_identity as identity
        # Frozen pre-cutover snapshots must neither be overwritten nor deleted by any mirror.
        records = tuple(record for record in records if record.tab != TechOperationTab.MEASURING
                        and not (record.tab in EQUIPMENT_TABS and equipment_tab(record.fields) == TechOperationTab.MEASURING))
        keep_tabs = (*keep_tabs, TechOperationTab.MEASURING)
        if self.session.get_bind().dialect.name == "postgresql":
            self.open_tables()
            # the registry rows first, in id order — the order every writer of a record takes (`hold`, then its table row):
            # a reload that deletes rows never waits on a writer that waits on it
            for owner in (ReferenceRecordRow, *MATERIAL_ROWS.values()):  # the last two bases have no registry row (`hold`)
                self.session.execute(select(owner.id).order_by(owner.id).with_for_update())
        rows = [*self.session.scalars(select(TechOperationRecordRow).where(
                    TechOperationRecordRow.tab != "ob", TechOperationRecordRow.material_archived.is_(False))),
                *self.session.scalars(select(EquipmentRecordRow)),
                *(row for model in (*MATERIAL_ROWS.values(), *RECORD_ROWS.values())
                  for row in self.session.scalars(select(model)))]
        matched = _match_stable(records, [row for row in rows if row.tab in _STABLE_TABS])
        # «В архив» (L15b): an archived record is the ERP's decision — a reload neither deletes it (the archive is keyed by
        # its id) nor brings its mirror row back as an active duplicate.
        archived_ids = {str(key).lower() for key in self.session.scalars(select(ReferenceEntryRow.normalized_key).where(
            ReferenceEntryRow.kind == ReferenceKind.RECORD_ARCHIVE.value))}
        archived_rows = {row.id for row in rows if str(row.id).lower() in archived_ids}
        archived_keys = {(family_root(TechOperationTab(row.tab)), row.mirror_key) for row in rows
                         if row.id in archived_rows and row.mirror_key}
        # One mirror row may generate several wire colours. A source tombstone blocks regeneration,
        # but existing siblings must survive even if they have never been edited in ERP.
        # Every row of an archived row's mirror key stays as it is (one mirror row gives every colour of a wire, and the
        # mirror cannot tell which colour is archived): the key is the ERP's now — not re-created, not deleted.
        of_erp = {row.id for row in rows if TechOperationTab(row.tab) in keep_tabs or
                  (preserve_erp_edits and row.edited_in_erp) or row.id in archived_rows}
        protected = of_erp | {row.id for row in rows if
                              (family_root(TechOperationTab(row.tab)), row.mirror_key) in archived_keys or
                              (family_root(TechOperationTab(row.tab)), row.mirror_key) in keep_mirror_keys}
        protected_keys = {(family_root(TechOperationTab(row.tab)), row.mirror_key) for row in rows
                          if row.id in protected and row.mirror_key}
        skipped, passed, wanted = {}, [], []
        for index, record in enumerate(records):
            row = matched.get(index)
            if ((row is not None and row.id in protected) or
                    (family_root(record.tab), record.mirror_key) in archived_keys or
                    (preserve_erp_edits and (family_root(record.tab), record.mirror_key) in protected_keys)):
                passed.append(record)
                if record.tab not in TERMINAL_TABS:  # whose line a terminal's is, its part says, not its mirror key: `_left_out`
                    key = family_root(record.tab).value
                    skipped[key] = skipped.get(key, 0) + 1
                continue
            if record.tab in keep_tabs:
                continue
            wanted.append((record, row))
        wanted, stay = self._without_kept_parts(wanted, (*passed, *deleted), rows, protected, of_erp)
        wanted = self._without_kept_wires(wanted, [row for row in rows if row.id in protected], skipped, sheet_rows)
        unrefreshed = tuple(sorted({row_article(row.fields or {}) or row.display_text for row in stay}))
        retained = protected | {row.id for _, row in wanted if row is not None}
        gone = {row.id for row in rows if row.id not in retained}
        identity.check_deletable(self.session, gone, reload=True)
        identity.forget(self.session, gone)
        for row in rows:
            if row.id in gone:
                self._delete_row(row)
        self.session.flush()
        for record, row in wanted:
            if row is not None:
                record = replace(record, id=row.id, equipment_model_id=getattr(row, "equipment_model_id", None))
            self._put(replace(record, edited_in_erp=False), row=row)
        self.session.flush()
        identity.reconcile(self.session, reload=True)
        identity.prune_models(self.session)
        meta = self.session.get(TechOperationSnapshotRow, "current")
        if meta is None:
            meta = TechOperationSnapshotRow(name="current", record_count=0)
            self.session.add(meta)
        meta.schema_version, meta.source_updated_at, meta.imported_at = schema_version, source_updated_at, imported_at
        meta.record_count = sum(self.counts().values())
        self.session.flush()
        left = {record.id for record in records} - {record.id for record, _row in wanted}
        edited, not_added = self._left_out([record for record in (*records, *deleted) if record.tab in TERMINAL_TABS], left, {row.id for row in stay}, {
            **dict.fromkeys((record.id for record in passed), "её место в листе занимает запись, правленная в ERP или архивная"),
            **dict.fromkeys((record.id for record in deleted), "удалена в ERP, или её место в листе занимала удалённая запись")})
        if edited:
            skipped[TechOperationTab.TERMINAL.value] = edited
        return SnapshotSkips(skipped, unrefreshed, not_added)

    def _left_out(self, lines, left, stay, why) -> tuple[int, dict[str, str]]:
        """What the load has not brought of these terminals of the sheet, asked of the base as it is now, whatever path a line was dropped by → (how many of the lines `left` have
        their row among the ERP's own, `SnapshotSkips.not_added`). A line is called by its article (`row_article`); its row is the one with this article letter for letter,
        else one with its part. A line whose row is in `stay` is told by that row (`SnapshotSkips.unrefreshed`). `why` — what is known of a dropped line, by its id."""
        names = lambda article: part_keys(article) or {article.casefold()} - {""}  # noqa: E731  (a short article has no key: it is compared itself)
        has: dict[str, set[tuple[str, UUID]]] = {}
        for model in (TerminalRecordRow, LugRecordRow) if lines else ():
            for record_id, fields in self.session.execute(select(model.id, model.fields)):
                terminal = TerminalRecord.from_fields(fields or {})
                for article in (terminal.article.strip(), terminal.article_bag.strip()):
                    for name in names(article):
                        has.setdefault(name, set()).add((article, record_id))
        edited, absent = 0, {}
        for line in lines:
            article, bag = row_article(line.fields), TerminalRecord.from_fields(line.fields).article_bag.strip()
            found = {place for name in names(article) for place in has.get(name, ())}
            if article and not found:
                absent[article] = why.get(line.id) or (f"её артикул BAG «{bag}» уже есть у другой строки базы" if has.keys() & names(bag) else "")
            elif line.id in left and not stay & ({row for text, row in found if text == article} or {row for _text, row in found}):
                edited += 1
        return edited, dict(sorted(absent.items()))

    @staticmethod
    def _without_kept_wires(wanted, kept, skipped, sheet_rows):
        """One row per mark × colour, by the key of the UNIQUE. A монтажный wire of the mirror whose mark × colour a row that stays
        has (edited in ERP, archived) is left out and counted with the lines passed over for the ERP's own record. A line whose
        mark is no mark («-»), or two lines of one mark × colour, stop the reload before anything is deleted, each named by its row."""
        def named(record) -> str:
            place = f"строка {sheet_rows[record.id]}: " if record.id in sheet_rows else ""
            return place + (f"«{cable_mark(record)}»" if str(record.fields.get("Марка") or "").strip() else f"марка пустая, «{record.display_text}»")

        taken = {(row.mark_twin_key, row.color_key) for row in kept if isinstance(row, WireRecordRow)}
        left, seen, nameless, twins = [], {}, {}, []
        for record, row in wanted:
            if record.tab == TechOperationTab.WIRE:
                keys = wire_row_keys(record.fields, cable_mark(record))
                if keys in taken:
                    family = family_root(record.tab).value
                    skipped[family] = skipped.get(family, 0) + 1
                    continue
                if not keys[0]:
                    nameless[sheet_rows.get(record.id, record.id)] = named(record)  # a line of several colours is named once
                elif keys in seen:
                    twins.append(f"{named(seen[keys])} и {named(record)} {wire_color_words(record.fields)}")
                else:
                    seen[keys] = record
            left.append((record, row))
        problems = [f"{words} — {'; '.join(found[:_LINES_NAMED])}" + (f" и ещё {len(found) - _LINES_NAMED}" if len(found) > _LINES_NAMED else "")
                    for words, found in (("нет марки", list(nameless.values())), ("две строки одной марки и цвета", twins)) if found]
        if problems:
            raise ReferenceValidationError(f"В таблице проводов {'; '.join(problems)}. Исправьте таблицу — ничего не загружено")
        return left

    @staticmethod
    def _without_kept_parts(wanted, passed, rows, protected, of_erp):
        """→ (the rows to write, the rows of the base that stay as they were and are not the ERP's own). A mirror row of a part whose row stays — `of_erp`: edited there,
        archived, of a table the reload leaves alone — is left out. That takes nothing away: a row of the base stays as it is too (added to `protected`) when no row that is still
        written brings its part, else the reload would delete the live row of a part and leave the archived one alone. So for the rows `passed` over by their
        mirror key as well, edited, archived or deleted in ERP: the key of a terminal is its maker, series, product and a number among the equal ones, a line
        added or deleted above hands it to another article. The row of the left-out row's own key stays only when the mirror has none of its parts any more.
        What stays keeps its parts, so it is asked again until nothing more is left out. Two rows of one part in the mirror itself stop the reload with both
        named: which is right nobody here can say."""
        def known(item) -> tuple[str, dict[str, str]]:
            return item.mirror_key, terminal_parts(item.fields or {})

        asked = {place: known(record) for place, (record, _row) in enumerate(wanted) if record.tab in TERMINAL_TABS}
        over = [("", known(record)[1]) for record in passed if record.tab in TERMINAL_TABS]
        base = {row.id: known(row) for row in rows if row.tab in TERMINAL_TITLES} if asked or over else {}
        kept = {key for record_id, (_mirror, parts) in base.items() if record_id in protected for key in parts}
        in_mirror = {key for _mirror, parts in (*asked.values(), *over) for key in parts}
        out: set[int] = set()
        found = over
        while True:
            coming = {key for place, (_mirror, parts) in asked.items() if place not in out for key in parts}
            mirrors, stands_for = {mirror for mirror, _parts in found if mirror}, {key for _mirror, parts in found for key in parts} - coming
            for record_id, (mirror, parts) in base.items():
                if record_id not in protected and (stands_for.intersection(parts) or mirror in mirrors and not in_mirror.intersection(parts)):
                    protected.add(record_id)
                    kept.update(parts)
            places = [place for place, (_mirror, parts) in asked.items() if place not in out and kept.intersection(parts)]
            if not places:
                break
            out.update(places)
            found = [asked[place] for place in places]
        seen: dict[str, tuple[int, str]] = {}
        for place, (_mirror, parts) in asked.items():
            for key, article in parts.items() if place not in out else ():
                if seen.setdefault(key, (place, article))[0] != place:
                    raise ReferenceValidationError(f"В таблице терминалов две строки одной детали: «{seen[key][1]}» и «{article}» — оставьте одну, ничего не загружено")
        return ([item for place, item in enumerate(wanted) if place not in out],
                [row for row in rows if row.id in base and row.id in protected and row.id not in of_erp])

    def metadata(self):
        row = self.session.get(TechOperationSnapshotRow, "current")
        if row is None: return None
        return {"schema_version": row.schema_version, "source_updated_at": row.source_updated_at,
                "imported_at": row.imported_at, "record_count": row.record_count}


# --- structured cable reference (cable_structure.py; migration 0089) ---

class WireGaugeRow(Base):
    __tablename__ = "wire_gauges"
    __table_args__ = (
        UniqueConstraint("awg", name="ux_wire_gauges_awg"),
        UniqueConstraint("section_mm2", name="ux_wire_gauges_section"),
        CheckConstraint("section_mm2 > 0", name="ck_wire_gauges_section_positive"),
        CheckConstraint("conductor_d_mm IS NULL OR conductor_d_mm > 0", name="ck_wire_gauges_conductor_positive"),
        CheckConstraint("awg IS NULL OR awg <> ''", name="ck_wire_gauges_awg_not_blank"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    awg: Mapped[str | None] = mapped_column(String(8), nullable=True)
    section_mm2: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    conductor_d_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class HookupWireRow(Base):
    __tablename__ = "hookup_wires"
    __table_args__ = (
        UniqueConstraint("mark_key", name="ux_hookup_wires_mark_key"),
        CheckConstraint("series <> ''", name="ck_hookup_wires_series_not_blank"),
        CheckConstraint("outer_d_mm IS NULL OR outer_d_mm > 0", name="ck_hookup_wires_outer_positive"),
        CheckConstraint("voltage_v IS NULL OR voltage_v > 0", name="ck_hookup_wires_voltage_positive"),
        CheckConstraint("temp_min_c IS NULL OR temp_max_c IS NULL OR temp_min_c < temp_max_c", name="ck_hookup_wires_temp_range"),
        CheckConstraint("insulation_thickness_mm IS NULL OR insulation_thickness_mm > 0",
                        name="ck_hookup_wires_insulation_thickness_positive"),
        Index("ix_hookup_wires_gauge_id", "gauge_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    mark: Mapped[str] = mapped_column(String(512), nullable=False)
    mark_key: Mapped[str] = mapped_column(String(512), nullable=False)
    series: Mapped[str] = mapped_column(String(255), nullable=False)
    gauge_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("wire_gauges.id", ondelete="RESTRICT"), nullable=False)
    insulation: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default="")
    outer_d_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    voltage_v: Mapped[int | None] = mapped_column(Integer, nullable=True)
    temp_min_c: Mapped[int | None] = mapped_column(Integer, nullable=True)
    temp_max_c: Mapped[int | None] = mapped_column(Integer, nullable=True)
    conductor_material: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    insulation_thickness_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CoaxCableRow(Base):
    __tablename__ = "coax_cables"
    __table_args__ = (
        UniqueConstraint("name_key", name="ux_coax_cables_name_key"),
        CheckConstraint("name <> ''", name="ck_coax_cables_name_not_blank"),
        CheckConstraint("span_from_mhz IS NULL OR span_from_mhz > 0", name="ck_coax_cables_span_from_positive"),
        CheckConstraint("span_to_ghz IS NULL OR span_to_ghz > 0", name="ck_coax_cables_span_to_positive"),
        CheckConstraint("span_from_mhz IS NULL OR span_to_ghz IS NULL OR span_from_mhz < span_to_ghz * 1000",
                        name="ck_coax_cables_span_order"),
        CheckConstraint("fc_ghz IS NULL OR fc_ghz > 0", name="ck_coax_cables_fc_positive"),
        CheckConstraint("max_operating_ghz IS NULL OR max_operating_ghz > 0", name="ck_coax_cables_operating_positive"),
        CheckConstraint("capacitance_pf_m IS NULL OR capacitance_pf_m > 0", name="ck_coax_cables_capacitance_positive"),
        CheckConstraint("max_power_w IS NULL OR max_power_w > 0", name="ck_coax_cables_power_positive"),
        CheckConstraint("max_power_at_mhz IS NULL OR max_power_at_mhz > 0", name="ck_coax_cables_power_freq_positive"),
        CheckConstraint("impedance_ohm IS NULL OR impedance_ohm > 0", name="ck_coax_cables_impedance_positive"),
        CheckConstraint("velocity_pct IS NULL OR (velocity_pct > 0 AND velocity_pct <= 100)", name="ck_coax_cables_velocity_pct"),
        CheckConstraint("shielding_db IS NULL OR shielding_db > 0", name="ck_coax_cables_shielding_positive"),
        CheckConstraint("bend_static_mm IS NULL OR bend_static_mm > 0", name="ck_coax_cables_bend_static_positive"),
        CheckConstraint("bend_dynamic_mm IS NULL OR bend_dynamic_mm > 0", name="ck_coax_cables_bend_dynamic_positive"),
        CheckConstraint("temp_min_c IS NULL OR temp_max_c IS NULL OR temp_min_c < temp_max_c", name="ck_coax_cables_temp_range"),
        CheckConstraint("voltage_max_v IS NULL OR voltage_max_v > 0", name="ck_coax_cables_voltage_positive"),
        CheckConstraint("weight_g_m IS NULL OR weight_g_m > 0", name="ck_coax_cables_weight_positive"),
        # 0225: a maker's card (maker + article, its type card), the rated span's lower end, return loss, documents
        CheckConstraint("(maker = '') = (article = '')", name="ck_coax_cables_maker_article"),
        CheckConstraint("maker = '' OR base_type <> ''", name="ck_coax_cables_maker_type"),
        CheckConstraint("min_operating_mhz IS NULL OR min_operating_mhz >= 0", name="ck_coax_cables_min_operating_positive"),
        CheckConstraint("min_operating_mhz IS NULL OR max_operating_ghz IS NULL OR min_operating_mhz < max_operating_ghz * 1000",
                        name="ck_coax_cables_operating_order"),
        CheckConstraint("return_loss_db IS NULL OR return_loss_db > 0", name="ck_coax_cables_return_loss_positive"),
        Index("ux_coax_cables_maker_article", "maker", "article", unique=True,
              postgresql_where=text("article <> ''"), sqlite_where=text("article <> ''")),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    name_key: Mapped[str] = mapped_column(String(255), nullable=False)
    family: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    full_name: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    span_from_mhz: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    span_to_ghz: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    span_note: Mapped[str] = mapped_column(String(2000), nullable=False, default="", server_default="")
    fc_ghz: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    fc_note: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    max_operating_ghz: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    max_operating_note: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    impedance_ohm: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    velocity_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    capacitance_pf_m: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    max_power_w: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    max_power_at_mhz: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    shielding_db: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    bend_static_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    bend_dynamic_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    temp_min_c: Mapped[Decimal | None] = mapped_column(Numeric(6, 1), nullable=True)
    temp_max_c: Mapped[Decimal | None] = mapped_column(Numeric(6, 1), nullable=True)
    voltage_max_v: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)
    weight_g_m: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    return_loss_db: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    maker: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    article: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    base_type: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    min_operating_mhz: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    documents: Mapped[list | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str] = mapped_column(Text(), nullable=False, default="", server_default="")
    param_notes: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    sources: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    confidence: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    changes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CoaxCableLayerRow(Base):
    __tablename__ = "coax_cable_layers"
    __table_args__ = (
        UniqueConstraint("cable_id", "layer", name="ux_coax_cable_layers_cable_layer"),
        CheckConstraint("layer IN ('core', 'dielectric', 'shield', 'jacket')", name="ck_coax_cable_layers_layer"),
        CheckConstraint("diameter_mm IS NULL OR diameter_mm > 0", name="ck_coax_cable_layers_diameter_positive"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    cable_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("coax_cables.id", ondelete="CASCADE"), nullable=False)
    layer: Mapped[str] = mapped_column(String(16), nullable=False)
    material: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default="")
    diameter_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)


class CoaxCableConnectorRow(Base):
    __tablename__ = "coax_cable_connectors"
    __table_args__ = (
        UniqueConstraint("cable_id", "family", name="ux_coax_cable_connectors_cable_family"),
        CheckConstraint("family <> ''", name="ck_coax_cable_connectors_family_not_blank"),
        CheckConstraint("max_ghz IS NULL OR max_ghz > 0", name="ck_coax_cable_connectors_max_positive"),
        CheckConstraint("span_to_ghz IS NULL OR span_to_ghz > 0", name="ck_coax_cable_connectors_span_positive"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    cable_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("coax_cables.id", ondelete="CASCADE"), nullable=False)
    family: Mapped[str] = mapped_column(String(128), nullable=False)
    max_ghz: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    max_note: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    span_to_ghz: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class CoaxCableMarkerRow(Base):
    __tablename__ = "coax_cable_markers"
    __table_args__ = (
        UniqueConstraint("cable_id", "freq_mhz", name="ux_coax_cable_markers_cable_freq"),
        CheckConstraint("freq_mhz IS NULL OR freq_mhz > 0", name="ck_coax_cable_markers_freq_positive"),
        CheckConstraint("vswr_max IS NULL OR vswr_max >= 1", name="ck_coax_cable_markers_vswr"),
        CheckConstraint("vswr_ref_assembly IS NULL OR vswr_ref_assembly >= 1", name="ck_coax_cable_markers_vswr_ref"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    cable_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("coax_cables.id", ondelete="CASCADE"), nullable=False)
    freq_mhz: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)  # NULL — the «Peak» marker
    vswr_max: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    vswr_ref_assembly: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    note: Mapped[str] = mapped_column(String(1000), nullable=False, default="", server_default="")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class CoaxCableAttenuationRow(Base):
    __tablename__ = "coax_cable_attenuation"
    __table_args__ = (
        UniqueConstraint("cable_id", "freq_mhz", "kind", "source", name="ux_coax_cable_attenuation_point"),
        CheckConstraint("freq_mhz > 0", name="ck_coax_cable_attenuation_freq_positive"),
        CheckConstraint("kind IN ('nominal', 'typical', 'max')", name="ck_coax_cable_attenuation_kind"),
        CheckConstraint("value > 0", name="ck_coax_cable_attenuation_value_positive"),
        CheckConstraint("unit IN ('dB/m', 'dB/100m', 'dB/km', 'dB/100ft', 'dB/ft')", name="ck_coax_cable_attenuation_unit"),
        CheckConstraint("ref_length_m > 0", name="ck_coax_cable_attenuation_length_positive"),
        CheckConstraint("loss_db_m > 0", name="ck_coax_cable_attenuation_loss_positive"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    cable_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("coax_cables.id", ondelete="CASCADE"), nullable=False)
    freq_mhz: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    ref_length_m: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    temp_c: Mapped[Decimal | None] = mapped_column(Numeric(6, 1), nullable=True)
    loss_db_m: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    derived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    interpolated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    source: Mapped[str] = mapped_column(String(1000), nullable=False, default="", server_default="")
    basis: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")


class CoaxCableAliasRow(Base):
    """Another name of a coax card (migration 0108): the key is unique across all cables."""
    __tablename__ = "coax_cable_aliases"
    __table_args__ = (
        UniqueConstraint("alias_key", name="ux_coax_cable_aliases_key"),
        CheckConstraint("alias <> ''", name="ck_coax_cable_aliases_alias_not_blank"),
        CheckConstraint("alias_key <> ''", name="ck_coax_cable_aliases_key_not_blank"),
        CheckConstraint("kind IN (" + ", ".join(f"'{kind}'" for kind in ALIAS_KINDS) + ")", name="ck_coax_cable_aliases_kind"),
        CheckConstraint("kind <> 'supplier_article' OR supplier <> ''", name="ck_coax_cable_aliases_article_supplier"),
        Index("ix_coax_cable_aliases_cable", "cable_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    cable_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("coax_cables.id", ondelete="CASCADE"), nullable=False)
    alias: Mapped[str] = mapped_column(String(500), nullable=False)
    alias_key: Mapped[str] = mapped_column(String(500), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    supplier: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    url: Mapped[str] = mapped_column(String(1000), nullable=False, default="", server_default="")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


def _gauge(row: WireGaugeRow) -> WireGauge:
    return WireGauge(row.id, row.awg, Decimal(row.section_mm2), None if row.conductor_d_mm is None else Decimal(row.conductor_d_mm),
                     position=row.position)


def _dec(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


class SqlAlchemyCableStructureRepository:
    def __init__(self, session: Session): self.session = session

    def gauges(self) -> list[WireGauge]:
        rows = self.session.scalars(select(WireGaugeRow).order_by(WireGaugeRow.position, WireGaugeRow.section_mm2))
        return [_gauge(row) for row in rows]

    def save_gauge(self, gauge: WireGauge) -> None:
        row = self.session.get(WireGaugeRow, gauge.id)
        if row is None: row = WireGaugeRow(id=gauge.id); self.session.add(row)
        row.awg = gauge.awg; row.section_mm2 = gauge.section_mm2; row.conductor_d_mm = gauge.conductor_d_mm
        row.position = gauge.position
        self.session.flush()

    def delete_gauge(self, gauge_id: UUID) -> None:
        self.session.execute(delete(WireGaugeRow).where(WireGaugeRow.id == gauge_id))
        self.session.flush()

    def gauge_usage(self) -> dict[UUID, int]:
        rows = self.session.execute(select(HookupWireRow.gauge_id, func.count()).group_by(HookupWireRow.gauge_id))
        return {gauge_id: count for gauge_id, count in rows}

    def hookups(self) -> list[HookupWire]:
        return [self._hookup(row) for row in self.session.scalars(select(HookupWireRow).order_by(HookupWireRow.mark_key))]

    def hookup(self, mark_key: str) -> HookupWire | None:
        row = self.session.scalar(select(HookupWireRow).where(HookupWireRow.mark_key == mark_key))
        return None if row is None else self._hookup(row)

    @staticmethod
    def _hookup(row: HookupWireRow) -> HookupWire:
        return HookupWire(row.id, row.mark, row.mark_key, row.series, row.gauge_id, row.insulation, _dec(row.outer_d_mm),
                          row.voltage_v, row.temp_min_c, row.temp_max_c, row.conductor_material or "",
                          _dec(row.insulation_thickness_mm))

    def save_hookup(self, wire: HookupWire, now: datetime) -> None:
        row = self.session.get(HookupWireRow, wire.id)
        if row is None: row = HookupWireRow(id=wire.id); self.session.add(row)
        row.mark = wire.mark; row.mark_key = wire.mark_key; row.series = wire.series; row.gauge_id = wire.gauge_id
        row.insulation = wire.insulation; row.outer_d_mm = wire.outer_d_mm; row.voltage_v = wire.voltage_v
        row.temp_min_c = wire.temp_min_c; row.temp_max_c = wire.temp_max_c; row.updated_at = now
        row.conductor_material = wire.conductor_material; row.insulation_thickness_mm = wire.insulation_thickness_mm
        self.session.flush()

    def cards(self) -> list[CoaxCard]:
        cables = list(self.session.scalars(select(CoaxCableRow).order_by(CoaxCableRow.position, CoaxCableRow.name)))
        ids = [row.id for row in cables]
        children: dict[UUID, dict[str, list]] = {cable_id: {"layers": [], "connectors": [], "markers": [], "attenuation": [], "aliases": []} for cable_id in ids}
        if ids:
            order = {layer: index for index, layer in enumerate(LAYERS)}
            for row in self.session.scalars(select(CoaxCableLayerRow).where(CoaxCableLayerRow.cable_id.in_(ids))):
                children[row.cable_id]["layers"].append(row)
            for row in self.session.scalars(select(CoaxCableConnectorRow).where(CoaxCableConnectorRow.cable_id.in_(ids)).order_by(CoaxCableConnectorRow.position)):
                children[row.cable_id]["connectors"].append(row)
            for row in self.session.scalars(select(CoaxCableMarkerRow).where(CoaxCableMarkerRow.cable_id.in_(ids)).order_by(CoaxCableMarkerRow.position)):
                children[row.cable_id]["markers"].append(row)
            for row in self.session.scalars(select(CoaxCableAttenuationRow).where(CoaxCableAttenuationRow.cable_id.in_(ids)).order_by(CoaxCableAttenuationRow.freq_mhz, CoaxCableAttenuationRow.kind)):
                children[row.cable_id]["attenuation"].append(row)
            for row in self.session.scalars(select(CoaxCableAliasRow).where(CoaxCableAliasRow.cable_id.in_(ids)).order_by(CoaxCableAliasRow.position)):
                children[row.cable_id]["aliases"].append(row)
        else:
            order = {}
        result = []
        for row in cables:
            own = children[row.id]
            result.append(CoaxCard(
                id=row.id, name=row.name, name_key=row.name_key, family=row.family,
                layers=tuple(CoaxLayer(item.layer, item.material, _dec(item.diameter_mm))
                             for item in sorted(own["layers"], key=lambda item: order.get(item.layer, 9))),
                connectors=tuple(CoaxConnector(item.family, _dec(item.max_ghz), item.max_note, _dec(item.span_to_ghz)) for item in own["connectors"]),
                markers=tuple(CoaxMarker(_dec(item.freq_mhz), _dec(item.vswr_max), item.note, _dec(item.vswr_ref_assembly))
                              for item in own["markers"]),
                attenuation=tuple(CoaxAttenuation(
                    _dec(item.freq_mhz), item.kind, _dec(item.value), item.unit, _dec(item.ref_length_m), _dec(item.temp_c),
                    _dec(item.loss_db_m), item.derived, item.interpolated, item.source, item.basis) for item in own["attenuation"]),
                span_from_mhz=_dec(row.span_from_mhz), span_to_ghz=_dec(row.span_to_ghz), span_note=row.span_note,
                fc_ghz=_dec(row.fc_ghz), notes=row.notes, sources=tuple(row.sources or ()), confidence=row.confidence,
                verified=row.verified, changes=tuple(row.changes or ()),
                params={key: _dec(getattr(row, key)) for key in PARAMS if getattr(row, key) is not None},
                position=row.position, fc_note=row.fc_note, max_operating_ghz=_dec(row.max_operating_ghz),
                max_operating_note=row.max_operating_note, param_notes=dict(row.param_notes or {}),
                full_name=row.full_name or "",
                aliases=tuple(CoaxAlias(item.alias, item.alias_key, item.kind, item.supplier, item.url) for item in own["aliases"]),
                maker=row.maker or "", article=row.article or "", base_type=row.base_type or "",
                min_operating_mhz=_dec(row.min_operating_mhz),
                documents=tuple(CoaxDocument(str(item.get("title") or ""), str(item.get("url") or ""), str(item.get("kind") or "page"))
                                for item in row.documents or () if isinstance(item, dict)),
            ))
        return result

    def replace_cards(self, cards: Sequence[CoaxCard], now: datetime) -> dict[str, int]:
        """Idempotent seed: a card per name key — kept id, its rows and children replaced by the file's when they
        differ (an unchanged card is not written); cards the file no longer names are removed with their children and
        aliases. The full name and the aliases are not the card file's (`replace_names`)."""
        existing = {row.name_key: row for row in self.session.scalars(select(CoaxCableRow))}
        stored = {card.name_key: card for card in self.cards()}
        keys = {card.name_key for card in cards}
        removed = [row.id for key, row in existing.items() if key not in keys]
        if removed:
            # the FK cascades on PostgreSQL; SQLite (tests, preview) does not enforce it, and an orphan name would
            # still hold its unique key
            self.session.execute(delete(CoaxCableAliasRow).where(CoaxCableAliasRow.cable_id.in_(removed)))
            self.session.execute(delete(CoaxCableRow).where(CoaxCableRow.id.in_(removed)))
        created = updated = 0
        for card in cards:
            row = existing.get(card.name_key)
            if row is None:
                row = CoaxCableRow(id=card.id); self.session.add(row); created += 1
            elif same_card(stored[card.name_key], card):
                continue
            else:
                updated += 1
                for child in (CoaxCableLayerRow, CoaxCableConnectorRow, CoaxCableMarkerRow, CoaxCableAttenuationRow):
                    self.session.execute(delete(child).where(child.cable_id == row.id))
            row.name = card.name; row.name_key = card.name_key; row.family = card.family
            row.span_from_mhz = card.span_from_mhz; row.span_to_ghz = card.span_to_ghz; row.span_note = card.span_note
            row.fc_ghz = card.fc_ghz; row.fc_note = card.fc_note; row.max_operating_ghz = card.max_operating_ghz
            row.max_operating_note = card.max_operating_note; row.param_notes = dict(card.param_notes)
            row.notes = card.notes; row.sources = list(card.sources)
            row.confidence = card.confidence; row.verified = card.verified; row.changes = list(card.changes)
            row.position = card.position; row.imported_at = now
            row.maker = card.maker; row.article = card.article; row.base_type = card.base_type
            row.min_operating_mhz = card.min_operating_mhz
            row.documents = [{"title": item.title, "url": item.url, "kind": item.kind} for item in card.documents]
            for key in PARAMS:
                setattr(row, key, card.params.get(key))
            self.session.flush()
            self.session.add_all(CoaxCableLayerRow(id=uuid4(), cable_id=row.id, layer=item.layer, material=item.material,
                                                   diameter_mm=item.diameter_mm) for item in card.layers)
            self.session.add_all(CoaxCableConnectorRow(id=uuid4(), cable_id=row.id, family=item.family, max_ghz=item.max_ghz,
                                                       max_note=item.max_note, span_to_ghz=item.span_to_ghz, position=index)
                                 for index, item in enumerate(card.connectors))
            self.session.add_all(CoaxCableMarkerRow(id=uuid4(), cable_id=row.id, freq_mhz=item.freq_mhz, vswr_max=item.vswr_max,
                                                    vswr_ref_assembly=item.vswr_ref, note=item.note, position=index)
                                 for index, item in enumerate(card.markers))
            self.session.add_all(CoaxCableAttenuationRow(
                id=uuid4(), cable_id=row.id, freq_mhz=item.freq_mhz, kind=item.kind, value=item.value, unit=item.unit,
                ref_length_m=item.ref_length_m, temp_c=item.temp_c, loss_db_m=item.loss_db_m, derived=item.derived,
                interpolated=item.interpolated, source=item.source, basis=item.basis) for item in card.attenuation)
        self.session.flush()
        return {"created": created, "updated": updated, "removed": len(removed)}

    def replace_names(self, names: dict[str, CoaxNames]) -> dict[str, int]:
        """Full name and aliases of each card (card name key → names; a card not given keeps its own). Written only
        where they differ: a second load with the same file changes nothing. Aliases of every changed card go first,
        so a name moving from one card to another never meets itself on the unique key."""
        rows = {row.name_key: row for row in self.session.scalars(select(CoaxCableRow))}
        cards = {card.name_key: card for card in self.cards()}
        changed = [key for key, item in names.items() if key in cards and cards[key].aliases != item.aliases]
        renamed = [key for key, item in names.items() if key in cards and cards[key].full_name != item.full_name]
        if changed:
            self.session.execute(delete(CoaxCableAliasRow).where(CoaxCableAliasRow.cable_id.in_([rows[key].id for key in changed])))
            self.session.flush()
        for key in renamed:
            rows[key].full_name = names[key].full_name
        added = removed = 0
        for key in changed:
            before = {alias.alias_key for alias in cards[key].aliases}
            after = {alias.alias_key for alias in names[key].aliases}
            added += len(after - before); removed += len(before - after)
            self.session.add_all(CoaxCableAliasRow(
                id=uuid4(), cable_id=rows[key].id, alias=alias.alias, alias_key=alias.alias_key, kind=alias.kind,
                supplier=alias.supplier, url=alias.url, position=index) for index, alias in enumerate(names[key].aliases))
        self.session.flush()
        return {"cables_changed": len(set(changed) | set(renamed)), "aliases_added": added, "aliases_removed": removed,
                "full_names_changed": len(renamed)}


# --- «Склад → база данных» journal (migration 0116): append-only, the repository only adds and reads ---

STOCK_LINK_EVENTS = tuple(event.value for event in StockLinkEvent)
STOCK_LINK_TABS = tuple(sorted(tab.value for tab in EDITABLE_TABS))
# Migration 0165 holds a literal copy (it added «lug» and the cable bases).
STOCK_LINK_TAB_CHECK = "record_tab IN (" + ", ".join(f"'{tab}'" for tab in STOCK_LINK_TABS) + ")"


class ReferenceStockLinkRow(Base):
    __tablename__ = "reference_stock_links"
    __table_args__ = (
        CheckConstraint("event IN ('linked', 'created', 'updated')", name="ck_reference_stock_links_event"),
        CheckConstraint("(CASE WHEN record_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN equipment_unit_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN heat_shrink_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN covering_id IS NULL THEN 0 ELSE 1 END) <= 1", name="ck_reference_stock_links_one_target"),
        CheckConstraint("(heat_shrink_id IS NULL OR record_tab = 'heat_shrink') AND "
                        "(covering_id IS NULL OR record_tab = 'cov')", name="ck_reference_stock_links_material_target"),
        CheckConstraint(STOCK_LINK_TAB_CHECK, name="ck_reference_stock_links_tab"),
        CheckConstraint("length(trim(grn)) > 0", name="ck_reference_stock_links_grn"),
        CheckConstraint("length(trim(record_text)) > 0", name="ck_reference_stock_links_record_text"),
        CheckConstraint("length(trim(actor_name)) > 0", name="ck_reference_stock_links_actor"),
        Index("ix_reference_stock_links_record_id", "record_id"),
        Index("ix_reference_stock_links_heat_shrink_id", "heat_shrink_id"),
        Index("ix_reference_stock_links_covering_id", "covering_id"),
        Index("ix_reference_stock_links_lot_id", "lot_id"),
        Index("ix_reference_stock_links_occurred_at", "occurred_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event: Mapped[str] = mapped_column(String(16), nullable=False)
    lot_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("warehouse_lots.id", ondelete="RESTRICT", name="fk_reference_stock_links_lot_id"),
        nullable=False)
    warehouse: Mapped[str] = mapped_column(String(8), nullable=False)
    grn: Mapped[str] = mapped_column(String(32), nullable=False)
    package: Mapped[str] = mapped_column(String(32), nullable=False)
    article: Mapped[str] = mapped_column(String(1024), nullable=False)
    name: Mapped[str] = mapped_column(String(1024), nullable=False)
    record_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        # A record of a registered base, by its id in the registry (0251): it survives a move between the bases.
        ForeignKey("reference_records.id", ondelete="SET NULL", name="fk_reference_stock_links_record_id"),
        nullable=True)
    record_tab: Mapped[str] = mapped_column(String(16), nullable=False)
    equipment_unit_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("equipment_units.id", ondelete="SET NULL", name="fk_reference_stock_links_equipment_unit"),
        nullable=True)
    heat_shrink_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("heat_shrink_records.id", ondelete="SET NULL", name="fk_reference_stock_links_heat_shrink_id"), nullable=True)
    covering_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("covering_records.id", ondelete="SET NULL", name="fk_reference_stock_links_covering_id"), nullable=True)
    record_text: Mapped[str] = mapped_column(String(2000), nullable=False)
    changes: Mapped[list] = mapped_column(JSON, nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)


class SqlAlchemyStockLinkRepository:
    def __init__(self, session: Session): self.session = session

    def add(self, entry: StockLinkEntry) -> None:
        article = entry.article
        self.session.add(ReferenceStockLinkRow(
            id=entry.id, occurred_at=entry.occurred_at, event=entry.event.value, lot_id=article.lot_id,
            warehouse=article.warehouse, grn=article.grn, package=article.package, article=article.article,
            name=article.name, record_id=None if entry.record_tab in (*EQUIPMENT_TABS, *MATERIAL_TABS[1:]) else entry.record_id,
            equipment_unit_id=entry.record_id if entry.record_tab in EQUIPMENT_TABS else None,
            heat_shrink_id=entry.record_id if entry.record_tab == TechOperationTab.HEAT_SHRINK else None,
            covering_id=entry.record_id if entry.record_tab == TechOperationTab.COVERING else None,
            record_tab=entry.record_tab.value,
            record_text=entry.record_text,
            changes=[{"field": change.field, "old": change.old, "new": change.new} for change in entry.changes],
            actor_id=entry.actor_id, actor_name=entry.actor_name,
        ))

    def list(self, *, record_id: UUID | None = None, lot_id: UUID | None = None, limit: int = 500) -> list[StockLinkEntry]:
        """Newest first."""
        statement = select(ReferenceStockLinkRow)
        if record_id is not None:
            statement = statement.where((ReferenceStockLinkRow.record_id == record_id) |
                                        (ReferenceStockLinkRow.equipment_unit_id == record_id) |
                                        (ReferenceStockLinkRow.heat_shrink_id == record_id) |
                                        (ReferenceStockLinkRow.covering_id == record_id))
        if lot_id is not None: statement = statement.where(ReferenceStockLinkRow.lot_id == lot_id)
        rows = self.session.scalars(statement.order_by(
            ReferenceStockLinkRow.occurred_at.desc(), ReferenceStockLinkRow.id.desc()).limit(limit))
        return [StockLinkEntry(
            id=row.id, occurred_at=row.occurred_at, event=StockLinkEvent(row.event),
            article=StockArticle(lot_id=row.lot_id, warehouse=row.warehouse, grn=row.grn, package=row.package,
                                 article=row.article, name=row.name),
            record_id=row.record_id or row.equipment_unit_id or row.heat_shrink_id or row.covering_id,
            record_tab=TechOperationTab(row.record_tab), record_text=row.record_text,
            changes=tuple(StockLinkChange(str(item.get("field", "")), str(item.get("old", "")), str(item.get("new", "")))
                          for item in row.changes or []),
            actor_id=row.actor_id, actor_name=row.actor_name,
        ) for row in rows]


class SqlAlchemyReferencesUnitOfWork:
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory; self.session: Session | None = None; self.committed = False
    def __enter__(self):
        self.committed = False; self.session = self.session_factory()
        self.references = SqlAlchemyReferenceRepository(self.session)
        self.tech_operations = SqlAlchemyTechOperationRepository(self.session)
        self.cable_structure = SqlAlchemyCableStructureRepository(self.session)
        self.audit = SqlAlchemyAuditRepository(self.session)
        self.stock_links = SqlAlchemyStockLinkRepository(self.session)
        from .equipment_identity import SqlAlchemyEquipmentRepository
        self.equipment = SqlAlchemyEquipmentRepository(self.session)
        return self
    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None: return
        if exc_type is not None or not self.committed: self.session.rollback()
        self.session.close()
    def commit(self) -> None:
        if self.session is None: raise RuntimeError("Unit of Work has not been entered")
        self.session.commit(); self.committed = True
