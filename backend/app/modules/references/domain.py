"""Pure reference-map and technology-catalog rules."""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from hashlib import sha256
from typing import Iterable, Mapping
from uuid import UUID, uuid4, uuid5

from .coverings import OVERRIDE_CHOICES, OVERRIDE_FIELD
from .lugs import TER_KIND_REASON, TER_KIND_VALUES
from .shrink_temperature import COLUMNS as SHRINK_TEMPERATURE_COLUMNS


class ReferenceValidationError(ValueError):
    @property
    def answer(self) -> dict:
        """What the refusal of the API carries beside `detail` (the words): the row that is there, the rows changed."""
        return {}


class StaleRecordError(Exception):
    @property
    def answer(self) -> dict:
        return {}


@dataclass(frozen=True)
class ExistingRecord:
    """The row a refused write met: the window opens it by `id` (REF-W17)."""
    id: UUID
    tab: str
    article: str  # as that row writes it, not as it was typed
    archived: bool = False

    def as_dict(self) -> dict:
        return {"id": str(self.id), "tab": self.tab, "article": self.article, "archived": self.archived}


class ExistingRecordError(ReferenceValidationError):
    """Such a record is already there; `existing` — which one."""

    def __init__(self, words: str, existing: ExistingRecord) -> None:
        self.existing = existing
        super().__init__(words)

    @property
    def answer(self) -> dict:
        return {"existing": self.existing.as_dict()}


class CableMarkInUseError(ReferenceValidationError):
    """A coax cable whose mark somebody names is not renamed: they find its D1–D3 by that mark."""

    def __init__(self, words: str, connectors: Iterable[tuple[UUID, str, str]], places: Iterable[str]) -> None:
        self.connectors = tuple(connectors)  # (record id, article, the cable it names)
        self.places = tuple(places)  # the ETKs, kit sets and drafts, by their names
        super().__init__(words)

    @property
    def answer(self) -> dict:
        return {"connectors": [{"id": str(record_id), "article": article, "wire": wire}
                               for record_id, article, wire in self.connectors], "places": list(self.places)}


class RecordInUseError(ReferenceValidationError):
    """«Удалить» of a record somebody names: it goes «В архив» instead (REF-W15)."""

    def __init__(self, places: Iterable[str]) -> None:
        self.places = tuple(places)  # every place, by its own name («ЭТК 713К.4 поз. КБ1, выдана»)
        shown = self.places[:PLACES_NAMED]
        more = f" и ещё {len(self.places) - len(shown)}" if len(self.places) > len(shown) else ""
        super().__init__(f"Удалить нельзя: запись или её название уже есть здесь — {'; '.join(shown)}{more}. "
                         "Перенесите её в архив: из выбора она уйдёт, а эти места найдут её как раньше")

    @property
    def answer(self) -> dict:
        return {"usage": {"places": list(self.places[:PLACES_NAMED]), "total": len(self.places), "complete": True}}


PLACES_NAMED = 12  # as many as «Где используется» names


@dataclass(frozen=True)
class MapChange:
    """A row of a map that is not what the client loaded: `was` None — added since, `now` None — removed since."""
    kind: str
    key: str
    was: str | None
    now: str | None

    @property
    def words(self) -> str:
        if self.was is None:
            return f"добавлено «{self.key}» → «{self.now}»"
        if self.now is None:
            return f"удалено «{self.key}» (было «{self.was}»)"
        if self.was == self.now:
            return f"переписан ключ «{self.key}»"
        return f"«{self.key}»: было «{self.was}», стало «{self.now}»"


_CHANGES_NAMED = 10


def maps_changed_words(changes: Iterable[MapChange]) -> str:
    changes = list(changes)
    named = "; ".join(change.words for change in changes[:_CHANGES_NAMED])
    more = f"; и ещё {len(changes) - _CHANGES_NAMED}" if len(changes) > _CHANGES_NAMED else ""
    return (f"Пока таблица была открыта, её изменили: {named}{more}. Ничего не записано — обновите страницу (F5) "
            "и повторите свою правку")


def map_changes_answer(changes: Iterable[MapChange]) -> dict:
    return {"code": "maps_changed", "changed": [
        {"map": change.kind, "key": change.key, "was": change.was, "now": change.now} for change in changes]}


class StaleMapsError(StaleRecordError):
    """«Соответствия»: the rows stored are not the ones the client loaded."""

    def __init__(self, changes: Iterable[MapChange]) -> None:
        self.changes = tuple(changes)
        super().__init__(maps_changed_words(self.changes))

    @property
    def answer(self) -> dict:
        return map_changes_answer(self.changes)


@dataclass(frozen=True)
class TerminalTwin:
    """The row of «Терминалы» / «Наконечники» that already has the part being written (`technology.part_keys`)."""
    article: str  # what is being written …
    bag: bool = False  # … into the BAG cell, not the REEL one
    row: str = ""  # that row, by its REEL article; "" — a race lost at the index: which row it is nobody knows
    row_bag: str = ""  # its BAG article, when the part stands there and not in the REEL cell
    table: str = ""  # its table; "" — the one being written
    archived: str | None = None  # why it is in the archive; None — it is live
    record_id: UUID | None = None  # that row; None — a race lost at the index
    tab: str = ""  # its base

    @property
    def place(self) -> str:
        return f"«{self.row}»" + (f" (артикул BAG «{self.row_bag}»)" if self.row_bag else "") + (f" в таблице «{self.table}»" if self.table else "")


@dataclass(frozen=True)
class SnapshotSkips:
    """What a reload has not taken from the mirror. `edited` — sheet → its lines passed over because the base keeps its own record, edited in ERP or archived. Of the
    terminals, by their articles: `unrefreshed` — the rows of the base that stay as they were and are neither edited (where edits are kept) nor archived; `not_added` —
    the lines whose article no row of the base has after the load → why, "" where nobody knows. That one is asked of the base, not of the paths a line is dropped by:
    a line of the sheet is in the base or it is named (coordinator 25.12.2026)."""
    edited: dict[str, int]
    unrefreshed: tuple[str, ...] = ()
    not_added: dict[str, str] = dc_field(default_factory=dict)


class TerminalTwinError(ReferenceValidationError):
    """A second row of one part: refused by whoever writes it, and by the UNIQUE index of `terminal_article_keys`."""

    def __init__(self, twin: TerminalTwin) -> None:
        self.twin = twin
        found = (f"Артикул BAG «{twin.article}»" if twin.bag else "Эта деталь") + f" уже есть в базе — {twin.place}"
        if not twin.row:
            words = f"Деталь «{twin.article}» только что записали другой строкой — обновите список и откройте её"
        elif twin.archived is not None:
            words = (f"{found}, но запись в архиве" + (f" (причина: {twin.archived})" if twin.archived else "")
                     + ". Включите «Архив» над таблицей и верните её из архива — вторую такую запись не создаю")
        elif twin.bag:
            words = f"{found}: у детали одна действующая строка, откройте её"
        else:
            words = f"{found}: вторую строку не создаю, откройте имеющуюся"
        super().__init__(words)

    @property
    def answer(self) -> dict:
        if self.twin.record_id is None:
            return {}
        return {"existing": ExistingRecord(self.twin.record_id, self.twin.tab, self.twin.row,
                                           self.twin.archived is not None).as_dict()}


class ReferenceKind(str, Enum):
    SUPPLIER = "supplier"
    COUNTRY = "country"
    GOST_AWG = "gost_awg"
    # «Кабели и провода»: БД.ПРОВ mark → the cable kind the user moved it to (coax / wire / multi / lan). The row itself
    # is in that kind's base (`CABLE_TAB_BY_KIND`, migration 0165); this map remembers the move by the mark, so a row of
    # that mark created anew (a mirror reload, an import) lands in the same base.
    CABLE_KIND = "cable_kind"
    # A column the owner added to a tech-operation table («+ Столбец», 14.10.2026): key «<tab>:<name>», value — the name
    # (every cable base and «Наконечники» are tabs of their own since migration 0165: «cab_coax:<name>», «lug:<name>»).
    # Fields are JSON, so the column is real in every record of the tab; this entry says it is the owner's.
    CUSTOM_COLUMN = "custom_column"
    # The shared column set of a table (owner 22.10.2026: «показывать все, но выбрать только нужные»): one entry per
    # table column, key «<table view>|<column key>», value «1» shown / «0» hidden, position — the column's place. A
    # table without entries has no shared set: it opens with its own defaults. Only visibility and order live here —
    # the data of a hidden column stays in the records, so the generator and the warehouse read it as before.
    COLUMN_VIEW = "column_view"
    REMOVED_COLUMN = "removed_column"  # A catalog column removed from its schema; its payload is retained.
    # An operation put in the archive («В архив», БД.ОП and its card template): key — the operation code, value — the reason
    # (may be empty). The code is the one thing the row and the template share, so the state sits on it: a row without a
    # template and a template without a row are archived the same way. The unique index (kind, normalized_key) lets a code
    # be archived once. Nothing is deleted: readers by code (issued ETK, norms, machine speed, journal) ignore this entry.
    OPERATION_ARCHIVE = "operation_archive"
    # A mistaken record of a base put in the archive («В архив», owner 21.12.2026 via L15): key and normalized key — the
    # record's id (a UUID is unique across the bases and stays with the row when it moves between the bases of its
    # sheet), value — the reason (required). The record keeps every cell; the lists and pickers leave it out, the
    # readers that resolve a text (ETK, generator, stock) still find it. The unique index lets a record be archived once.
    RECORD_ARCHIVE = "record_archive"


# The three maps of «Соответствия» / ГОСТ→AWG; a maps save never touches the other kinds.
MAP_KINDS = (ReferenceKind.SUPPLIER, ReferenceKind.COUNTRY, ReferenceKind.GOST_AWG)
# «Прочие кабели» is gone (owner 20.10.2026): every БД.ПРОВ row is коаксиальный, монтажный, многожильный or — since
# 25.10.2026 (migration 0150) — an ETHERNET cable («lan»).
CABLE_KIND_VALUES = ("coax", "wire", "multi", "lan")
CABLE_KIND_REASON = "Список кабеля: коаксиальные, монтажные, многожильные или кабели Ethernet"


class TechOperationTab(str, Enum):
    """A base of «База данных» — its own table (owner 28–29.10.2026: «каждая вкладка в БД — это отдельная таблица БД»).
    The lugs and the cable kinds were lists inside БД.ТЕР / БД.ПРОВ (a `ter_kind` / `cable_kind` flag, migrations 0131,
    0150, 0155); since migration 0165 each is a tab of its own."""
    EQUIPMENT = "ob"
    MEASURING = "ob_measuring"
    SUPPORTING = "ob_support"
    APPLICATORS = "ob_applicators"
    DIES = "ob_dies"
    TOOLS = "ob_tools"
    OPERATION = "op"
    TERMINAL = "ter"  # «Терминалы»: the crimp contacts of connector housings
    LUG = "lug"  # «Наконечники»: НШВ / НКИ / РПИ… (lugs.py)
    COAX = "coax"
    WIRE = "prov"  # «Монтажные провода»
    CAB_COAX = "cab_coax"  # «Коаксиальные кабели»
    CAB_MULTI = "cab_multi"  # «Многожильные кабели»
    CAB_LAN = "cab_lan"  # «Кабели Ethernet»
    MATERIAL = "mat"
    HEAT_SHRINK = "heat_shrink"
    COVERING = "cov"
    KAB_COAX = "kab_coax"  # СПР.КАБ, верхняя таблица: коаксиал, D1–D3
    KAB_AWG = "kab_awg"  # СПР.КАБ, нижняя таблица: AWG → сечение, Ø жилы, Ø изоляции по маркам


# The bases that came out of one mirror sheet («семейство»): БД.ТЕР → «Терминалы» + «Наконечники», БД.ПРОВ → the four
# cable bases. A mirror reload replaces a family as a whole and routes each sheet row to its base (`application.
# replace_snapshot_detailed`); a row moved or edited in ERP is known by (family, mirror key) whatever base it is in.
TERMINAL_TABS = (TechOperationTab.TERMINAL, TechOperationTab.LUG)
TERMINAL_TITLES = {TechOperationTab.TERMINAL.value: "Терминалы", TechOperationTab.LUG.value: "Наконечники"}
EQUIPMENT_TABS = (TechOperationTab.EQUIPMENT, TechOperationTab.MEASURING, TechOperationTab.SUPPORTING,
                  TechOperationTab.APPLICATORS, TechOperationTab.DIES, TechOperationTab.TOOLS)
# «Группа на экране» of an equipment model (owner 21.11.2026, migration 0216 holds the CHECK): the group of the screen
# «Производство → Оборудование» its machines stand in, in the screen's order. Empty — the keyword rule of
# `production.machines.screen_group_of` decides.
SCREEN_GROUPS: dict[str, str] = {
    "cut": "Резка", "cut_crimp": "Резка и опрессовка", "strip": "Зачистка", "crimp": "Опрессовка",
    "solder": "Пайка и усадка", "marking": "Маркировка", "analyzers": "Анализаторы цепей",
    "printers": "Принтеры и МФУ", "other": "Прочее",
}
CABLE_TABS = (TechOperationTab.CAB_COAX, TechOperationTab.WIRE, TechOperationTab.CAB_MULTI, TechOperationTab.CAB_LAN)
MATERIAL_TABS = (TechOperationTab.MATERIAL, TechOperationTab.HEAT_SHRINK, TechOperationTab.COVERING)
MATERIAL_CATALOG_TABS = MATERIAL_TABS[1:]
# The bases whose mistaken record goes «В архив» (owner 21.12.2026 via L15); «Термоусадка» and «Оболочки» since 27.12.2026
# (REF-W15): their delete (`delete_record(catalog_only=True)`) stays only for a record nothing names. The operations have
# their own archive, the equipment its own delete.
ARCHIVABLE_TABS = (TechOperationTab.TERMINAL, TechOperationTab.LUG, TechOperationTab.COAX, *CABLE_TABS, *MATERIAL_TABS)
# The cable kind (`cables.CableKind`, the API's «список кабелей») ↔ its base; the БД.ТЕР kind (contact / lug) ↔ its base.
CABLE_TAB_BY_KIND: dict[str, TechOperationTab] = dict(zip(("coax", "wire", "multi", "lan"), CABLE_TABS))
CABLE_KIND_BY_TAB: dict[TechOperationTab, str] = {tab: kind for kind, tab in CABLE_TAB_BY_KIND.items()}
TER_TAB_BY_KIND: dict[str, TechOperationTab] = dict(zip(TER_KIND_VALUES, TERMINAL_TABS))
TER_KIND_BY_TAB: dict[TechOperationTab, str] = {tab: kind for kind, tab in TER_TAB_BY_KIND.items()}


def tab_family(tab: TechOperationTab) -> tuple[TechOperationTab, ...]:
    """The bases of the mirror sheet `tab` belongs to (itself alone for a base of its own sheet)."""
    return (EQUIPMENT_TABS if tab in EQUIPMENT_TABS else TERMINAL_TABS if tab in TERMINAL_TABS
            else CABLE_TABS if tab in CABLE_TABS else MATERIAL_TABS if tab in MATERIAL_TABS else (tab,))


def family_root(tab: TechOperationTab) -> TechOperationTab:
    """The sheet base of a family: «ter» for «Наконечники», «prov» for a cable base; else the tab itself. The schema of
    the sheet (`technology._TECH_SCHEMA`, `BASE_COLUMNS`) is the root's."""
    return (TechOperationTab.EQUIPMENT if tab in EQUIPMENT_TABS else TechOperationTab.TERMINAL if tab in TERMINAL_TABS
            else TechOperationTab.WIRE if tab in CABLE_TABS else TechOperationTab.MATERIAL if tab in MATERIAL_TABS else tab)


def cable_tab(kind: object) -> TechOperationTab:
    """The base of a cable kind («coax» → «cab_coax»…); an unknown kind is refused in words."""
    value = getattr(kind, "value", kind)
    if value not in CABLE_TAB_BY_KIND:
        raise ReferenceValidationError(CABLE_KIND_REASON)
    return CABLE_TAB_BY_KIND[value]


def ter_tab(kind: object) -> TechOperationTab:
    """The base of a БД.ТЕР kind («contact» → «ter», «lug» → «lug»); an unknown kind is refused in words."""
    if kind not in TER_TAB_BY_KIND:
        raise ReferenceValidationError(TER_KIND_REASON)
    return TER_TAB_BY_KIND[kind]


_URL_HOST = re.compile(r"^[a-z]+://([^/]+)")


def normalized_supplier_key(value: str) -> str:
    """SUPPLYMAP Schema.gs supplierKey_ (RF-1): a link or a bare domain → the host without `www.`, lower case; anything
    without a dot (or with a space) is a literal key kept as typed, lower case — «Склад», «Фраксис», «Вода»,
    «КабельРФ» are real keys of SUPPLIER_BY_LINK."""
    text = str(value or "").strip().lower()
    if not text:
        raise ReferenceValidationError("Ключ поставщика обязателен")
    match = _URL_HOST.match(text)
    host = match.group(1) if match else text.split("/")[0]
    if " " not in host and "." in host:
        return host.removeprefix("www.")
    return text


# SUPPLYMAP Config.gs SUPPLIER_BY_LINK: the seed shown while the maps were never saved (References.gs getReferences).
SUPPLIER_BY_LINK: tuple[tuple[str, str], ...] = (
    ("kroks.ru", 'ООО "Крокс Плюс"'),
    ("baltic-signal.ru", 'ООО "Интеллектуальная техника"'),
    ("arlight.moscow", 'ООО "Лайтверк"'),
    ("texenergo.ru", 'ООО "МФК Техенерго"'),
    ("cabeus.ru", 'ООО "Анлан"'),
    ("chipdip.ru", 'АО "ЧИП И ДИП"'),
    ("gsm-repiteri.ru", 'ООО "Интеллектуальная техника"'),
    ("фраксис", "Склад"),
    ("склад", "Склад"),
    ("paritet.su", "Паритет"),
    ("dart.moscow", 'ООО "Дарт Холдинг"'),
    ("кабельрф", 'ООО "ЭЛЕКТРОПОСТАВЩИК"'),
    ("cable.ru", 'ООО "ЭЛЕКТРОПОСТАВЩИК"'),
    ("etm.ru", 'АО "ТД "Электротехмонтаж"'),
    ("anycubic3d.ru", "ИП Донскова Валентина Ивановна"),
    ("1001krep.ru", 'ООО "1001 КРЕПЕЖ"'),
    ("krepcom.ru", 'ООО "Спецкрепеж"'),
    ("lider-3d.ru", 'ООО "Двигатель Прогресса"'),
    ("vseinstrumenti.ru", 'ООО "Все Инструменты"'),
    ("supereyes.ru", "ИП Реснянский Андрей Александрович"),
    ("vegatel.ru", 'ООО "Вегател"'),
    ("вода", 'ООО "Польза природы"'),
    ("ozon.ru", 'ООО "Интернет Решения"'),
    ("3d-m.ru", "ИП Гусев Максим Николаевич"),
    ("olmitec.ru", 'ООО "ОЛНАКС"'),
    ("electro-mpo.ru", 'ЗАО МПО "Электромонтаж"'),
    ("snabcable.ru", 'ООО "Снабкабель"'),
    ("promelec.ru", 'ООО ТД "Промэлектроника"'),
    ("kvt-pro.ru", 'ООО "Немецкие инструменты"'),
    ("elitan.ru", 'ООО "Элитан Трейд"'),
    ("prodiel.ru", 'ООО "Продиэл"'),
    ("dart.com.ru", 'ООО "Дарт Холдинг"'),
)


# Seed «Изготовитель → страна» (owner 12.10.2026: the map was empty on production). Country = the maker's home
# country (HQ / brand origin), in Russian. The effective map is the saved entries plus this seed for every key not
# saved (`merge_country_pairs`), so one manual row never hides the rest. Keys match by `normalized_manufacturer_key`
# (case and spaces only), so spelling variants («Würth»/«Wurth», «ООО …») are separate rows.
# Names typed in our reference data (БД.ТЕР / БД.МАТ / БД.ОБ / БД.КОАКС) whose country is certain:
_COUNTRY_SEED_OUR_DATA: tuple[tuple[str, str], ...] = (
    ("3M", "США"),
    ("Agilent", "США"),
    ("Bambu Lab", "Китай"),
    ("Bixolon", "Южная Корея"),
    ("Breks (Брянск)", "Россия"),
    ("Chenzhen Aituo Automation Device", "Китай"),
    ("Connfly", "Китай"),
    ("CREALITY", "Китай"),
    ("DKC", "Россия"),
    ("Dremel", "США"),
    ("Felder GmbH Loettechnik", "Германия"),
    ("Henkel (Loctite)", "Германия"),
    ("Hirose", "Япония"),
    ("Hsuan Mao", "Тайвань"),
    ("HSM (Hsuan Mao)", "Тайвань"),
    ("Huber+Suhner", "Швейцария"),
    ("I-PEX", "Япония"),
    ("I-PEX (аналог)", "Япония"),
    ("JAE", "Япония"),
    ("Jonnesway", "Тайвань"),
    ("JST", "Япония"),
    ("Kafuter", "Китай"),
    ("KLS Electronic", "Китай"),
    ("Makita", "Япония"),
    ("Ningbo Daai Machine", "Китай"),
    ("Ningbo SMAN", "Китай"),
    ("Raychman", "Россия"),
    ("Raychman / Протон", "Россия"),
    ("REMEZA", "Беларусь"),
    ("REXANT", "Россия"),
    ("Robatech", "Швейцария"),
    ("Rosenberger", "Германия"),
    ("Samtec", "США"),
    ("Schlemmer", "Германия"),
    ("Shenzhen Woer (WOER)", "Китай"),
    ("Sumitomo", "Япония"),
    ("Supvan technology", "Китай"),
    ("TE", "Швейцария"),
    ("TE Connectivity", "Швейцария"),
    ("TE Connectivity / AMP", "Швейцария"),
    ("TE Connectivity / Deutsch", "Швейцария"),
    ("TE Connectivity / Raychem", "Швейцария"),
    ("Testo", "Германия"),
    ("TOPEX", "Польша"),
    ("Ural PAK", "Россия"),
    ("Vancol Electric (Китай)", "Китай"),
    ("Wanptek", "Китай"),
    ("Yueqing Chaodao", "Китай"),
    ("Yueqing Vancol (Китай)", "Китай"),
    ("Yueqing Vancol (Китай) / МПО Электромонтаж", "Китай"),
    ("ВНИИР-Прогресс", "Россия"),
    ("Зубр", "Россия"),
    ("КВТ", "Россия"),
    ("КВТ Калуга", "Россия"),
    ("Лакокраска-Я", "Россия"),
    ("СЦНК", "Россия"),
    ("Технология-Пласт", "Россия"),
    ("Электромонтаж", "Россия"),
    ("Этиол / Спектр изопласт", "Россия"),
    ("ДКС", "Россия"),
)

# Main makers of our field (connectors, RF, terminals, wire and cable, tools, heat-shrink, electronics). An ambiguous
# brand takes its HQ country: TE / Raychem / Tyco / AMP / Deutsch → Швейцария, Weller → Германия.
_COUNTRY_SEED_GENERAL: tuple[tuple[str, str], ...] = (
    ("ABB", "Швейцария"),
    ("Alpha Wire", "США"),
    ("AMP", "Швейцария"),
    ("Amphenol", "США"),
    ("Anderson Power Products", "США"),
    ("Balluff", "Германия"),
    ("Belden", "США"),
    ("Binder", "Германия"),
    ("Bosch", "Германия"),
    ("Bourns", "США"),
    ("Cembre", "Италия"),
    ("Cinch", "США"),
    ("Deutsch", "Швейцария"),
    ("Draka", "Нидерланды"),
    ("Eaton", "Ирландия"),
    ("Ersa", "Германия"),
    ("Fischer Connectors", "Швейцария"),
    ("Fluke", "США"),
    ("General Cable", "США"),
    ("Glenair", "США"),
    ("Habia Cable", "Швеция"),
    ("Hakko", "Япония"),
    ("Harting", "Германия"),
    ("Harwin", "Великобритания"),
    ("Hellermann Tyton", "Германия"),
    ("HellermannTyton", "Германия"),
    ("Helukabel", "Германия"),
    ("Hirschmann", "Германия"),
    ("Hosiden", "Япония"),
    ("Huber & Suhner", "Швейцария"),
    ("Huber Suhner", "Швейцария"),
    ("Igus", "Германия"),
    ("Infineon", "Германия"),
    ("ITT Cannon", "США"),
    ("Klauke", "Германия"),
    ("Klein Tools", "США"),
    ("Knipex", "Германия"),
    ("Lapp", "Германия"),
    ("Legrand", "Франция"),
    ("Lemo", "Швейцария"),
    ("Leoni", "Германия"),
    ("Littelfuse", "США"),
    ("Lumberg", "Германия"),
    ("Metcal", "США"),
    ("Mini-Circuits", "США"),
    ("Molex", "США"),
    ("Murata", "Япония"),
    ("Murrelektronik", "Германия"),
    ("Neutrik", "Лихтенштейн"),
    ("Nexans", "Франция"),
    ("NXP", "Нидерланды"),
    ("ODU", "Германия"),
    ("Omron", "Япония"),
    ("Panasonic", "Япония"),
    ("Panduit", "США"),
    ("Pasternack", "США"),
    ("Pepperl+Fuchs", "Германия"),
    ("Phoenix Contact", "Германия"),
    ("Pressmaster", "Швейцария"),
    ("Prysmian", "Италия"),
    ("Radiall", "Франция"),
    ("Raychem", "Швейцария"),
    ("Rennsteig", "Германия"),
    ("Rittal", "Германия"),
    ("Schneider Electric", "Франция"),
    ("Siemens", "Германия"),
    ("Souriau", "Франция"),
    ("Staubli", "Швейцария"),
    ("Stäubli", "Швейцария"),
    ("STMicroelectronics", "Швейцария"),
    ("Sumitomo Electric", "Япония"),
    ("Switchcraft", "США"),
    ("TDK", "Япония"),
    ("Telegaertner", "Германия"),
    ("Telegartner", "Германия"),
    ("Telegärtner", "Германия"),
    ("Texas Instruments", "США"),
    ("Times Microwave", "США"),
    ("Turck", "Германия"),
    ("Tyco Electronics", "Швейцария"),
    ("Vishay", "США"),
    ("Wago", "Германия"),
    ("Weidmuller", "Германия"),
    ("Weidmüller", "Германия"),
    ("Weipu", "Китай"),
    ("Weller", "Германия"),
    ("Wiha", "Германия"),
    ("Wurth Elektronik", "Германия"),
    ("Würth Elektronik", "Германия"),
    ("Yageo", "Тайвань"),
    ("Yazaki", "Япония"),
    ("Беларускабель", "Беларусь"),
    ("Иркутсккабель", "Россия"),
    ("Кабельный завод «Спецкабель»", "Россия"),
    ("Камкабель", "Россия"),
    ("Карачевский завод «Электродеталь»", "Россия"),
    ("Кирскабель", "Россия"),
    ("Кольчугинский завод", "Россия"),
    ("Москабельмет", "Россия"),
    ("Подольсккабель", "Россия"),
    ("Рыбинсккабель", "Россия"),
    ("Сарансккабель", "Россия"),
    ("Севкабель", "Россия"),
    ("Спецкабель", "Россия"),
    ("Томсккабель", "Россия"),
    ("Уралкабель", "Россия"),
    ("Элекон", "Россия"),
    ("Электродеталь", "Россия"),
    ("Электрокабель Кольчугинский", "Россия"),
    ("Электроконтакт", "Россия"),
)

COUNTRY_BY_MANUFACTURER: tuple[tuple[str, str], ...] = tuple(
    sorted({
        " ".join(name.casefold().split()): (name, country)
        for name, country in _COUNTRY_SEED_GENERAL + _COUNTRY_SEED_OUR_DATA
    }.values(), key=lambda pair: pair[0].casefold())
)


def merge_country_pairs(saved: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """The effective «Изготовитель → страна» map: the saved rows (as saved, in their order) and then every seed row
    whose normalized key is not saved — saved wins per key, the seed fills the rest."""
    result = [(key, value) for key, value in saved]
    taken = set()
    for key, _ in result:
        try:
            taken.add(normalized_manufacturer_key(key))
        except ReferenceValidationError:
            continue
    result.extend((name, country) for name, country in COUNTRY_BY_MANUFACTURER if normalized_manufacturer_key(name) not in taken)
    return result


MAP_TITLES = {  # kind → (the table, its key, its value) as the screen names them
    ReferenceKind.SUPPLIER: ("Домен → поставщик", "домен", "поставщик"),
    ReferenceKind.COUNTRY: ("Изготовитель → страна", "изготовитель", "страна"),
    ReferenceKind.GOST_AWG: ("ГОСТ → AWG", "сечение", "AWG"),
}


def pair_is_blank(key: str, value: str) -> bool:
    """A wholly empty row («+ Запись» not filled in) is no row; a half-filled one is refused (`half_filled_problem`)."""
    return not str(key or "").strip() and not str(value or "").strip()


def half_filled_problem(kind: ReferenceKind, key: str, value: str) -> str | None:
    """Why a map row cannot be stored — one of its two cells is empty (REF-W16: it was dropped in silence)."""
    key, value = str(key or "").strip(), str(value or "").strip()
    if bool(key) == bool(value):
        return None
    table, key_title, value_title = MAP_TITLES[kind]
    return f"«{table}»: у строки «{key or value}» не заполнено: {value_title if key else key_title}"


def normalized_manufacturer_key(value: str) -> str:
    key = " ".join(str(value or "").strip().casefold().split())
    if not key:
        raise ReferenceValidationError("Изготовитель обязателен")
    return key


def normalized_section_key(value: str) -> str:
    raw = str(value or "").strip().replace(",", ".")
    try:
        section = Decimal(raw)
    except InvalidOperation:
        section = Decimal(0)
    if not section.is_finite() or section <= 0:
        raise ReferenceValidationError("Сечение ГОСТ укажите числом в мм², например 0,35")
    return format(section.normalize(), "f")


def cable_key(value: object) -> str:
    """The ETK generator's cable key (tcGenLogic `coaxCableDiaLookup_` / `coaxDiaFromRecords`): lower case without
    whitespace and hyphens — «RG-316», «RG 316» and «rg316» are one cable."""
    return re.sub(r"[\s-]", "", str(value or "").lower())


_TIMES = re.compile(r"(?<=\d)[xх×](?=[\d(])")
_COMMA = re.compile(r"(?<=\d),(?=\d)")
_LOOSE_HYPHEN = re.compile(r"(?<!\d)[-‐‑‒–—−]|[-‐‑‒–—−](?!\d)")


def _fold_size(key: str) -> str:
    """The size inside a lower-case key without spaces: «2×0,5», «2х0,5» (Cyrillic) and «2x0.5» are one size."""
    return _COMMA.sub(".", _TIMES.sub("x", key.replace("×", "x")))


def cable_twin_key(value: object) -> str:
    """`cable_key` with the size folded — ONLY to refuse a second row of one cable (REF-W07). Whoever looks a cable up
    (the ETK generator, the D table, the cards) keeps `cable_key`: the stored rows and cards answer as before."""
    return _fold_size(cable_key(value))


def article_twin_key(value: object) -> str:
    """An article to refuse a second row by: no case, spaces, the size folded, no hyphen beside a letter — «SMA-female
    RG-316» = «SMA female RG 316». A hyphen between digits stays: «1-11» and «11-1» are two articles."""
    return _fold_size(_LOOSE_HYPHEN.sub("", "".join(str(value or "").casefold().split())))


def normalized_cable_key(value: str) -> str:
    key = cable_key(value)
    if not key:
        raise ReferenceValidationError("Марка кабеля обязательна")
    return key


def _awg_value(value: str) -> str:
    raw = str(value or "").strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 40:
        raise ReferenceValidationError("AWG укажите целым числом от 1 до 40")
    return str(int(raw))


_KEY_NORMALIZERS = {
    ReferenceKind.SUPPLIER: normalized_supplier_key,
    ReferenceKind.COUNTRY: normalized_manufacturer_key,
    ReferenceKind.GOST_AWG: normalized_section_key,
    ReferenceKind.CABLE_KIND: normalized_cable_key,
    ReferenceKind.CUSTOM_COLUMN: lambda key: " ".join(str(key).casefold().split()),
    ReferenceKind.COLUMN_VIEW: lambda key: " ".join(str(key).casefold().split()),
    ReferenceKind.REMOVED_COLUMN: lambda key: " ".join(str(key).casefold().split()),
    ReferenceKind.OPERATION_ARCHIVE: lambda key: archive_key(key),
    ReferenceKind.RECORD_ARCHIVE: lambda key: str(key).strip().lower(),
}


def archived_operations(entries: Iterable[ReferenceEntry]) -> dict[str, str]:
    """Operation code (casefolded) → the reason it was archived ('' — none given)."""
    return {entry.normalized_key: entry.value for entry in entries if entry.kind == ReferenceKind.OPERATION_ARCHIVE}


def archived_records(entries: Iterable[ReferenceEntry]) -> dict[str, str]:
    """Record id (lower-case text) → the reason it was archived, of every archived record of the bases."""
    return {entry.normalized_key: entry.value for entry in entries if entry.kind == ReferenceKind.RECORD_ARCHIVE}


OPERATION_ARCHIVE_NS = UUID("6f0a1c52-3d1e-4c63-9a55-0b1f6f7d2a10")


def archive_aggregate(code: str) -> UUID:
    """The journal aggregate of one archived code: the facts query reads exactly these events, not the whole journal."""
    return uuid5(OPERATION_ARCHIVE_NS, archive_key(code))


_SIDE_MARK = re.compile(r"\s*\((?:[AaBbАаВв])\)\s*$")


def archive_key(code: object) -> str:
    """The one key of an operation code, for the archive and for «what the card already has» (techcards/archive_keep.py,
    frontend archivedRefs.ts): without case, a «КОД | название» tail or a side mark."""
    text = str(code or "").split("|")[0].strip()
    return _SIDE_MARK.sub("", text).strip().casefold()


@dataclass(frozen=True)
class ReferenceEntry:
    id: UUID
    kind: ReferenceKind
    key: str
    normalized_key: str
    value: str
    position: int

    @classmethod
    def create(cls, kind: ReferenceKind, key: str, value: str, position: int) -> ReferenceEntry:
        clean_key = str(key or "").strip()
        clean_value = str(value or "").strip()
        if not clean_value:
            raise ReferenceValidationError("Значение справочника обязательно")
        if kind == ReferenceKind.GOST_AWG:
            clean_value = _awg_value(clean_value)
        if kind == ReferenceKind.CABLE_KIND and clean_value not in CABLE_KIND_VALUES:
            raise ReferenceValidationError(CABLE_KIND_REASON)
        normalized = _KEY_NORMALIZERS[kind](clean_key)
        return cls(uuid4(), kind, clean_key, normalized, clean_value, position)


def gost_awg_map(entries: Iterable[ReferenceEntry]) -> dict[str, int]:
    """Workshop ГОСТ section → AWG (SUPPLYMAP СПР.КАБ) for wire-section lookup."""
    return {entry.normalized_key: int(entry.value) for entry in entries if entry.kind == ReferenceKind.GOST_AWG}


@dataclass(frozen=True)
class TechOperationRecord:
    id: UUID
    tab: TechOperationTab
    display_text: str
    normalized_search: str
    source_sheet: str
    sort_key: str
    fields: dict[str, str]
    mirror_key: str = ""  # identity of the mirror row this record came from ('' — created in ERP); survives ERP edits
    edited_in_erp: bool = False  # edited/created in ERP: a mirror reload never overwrites or deletes it
    # БД.ОБ: the equipment model the unit belongs to (`equipment_models`, migration 0171); None elsewhere and on a
    # unit not saved yet (the repository gives it the model of its name + article + maker).
    equipment_model_id: UUID | None = None
    material_group: str = ""
    classification_status: str = ""

    # The cable kind (coax / wire / multi / lan) of a cable base's record and the БД.ТЕР kind (contact / lug) of a
    # «Терминалы» / «Наконечники» record — read from the tab (migration 0165 dropped the stored flags); None elsewhere.
    # The API still returns them, so the generator payloads keep their shape.
    @property
    def cable_kind(self) -> str | None:
        return CABLE_KIND_BY_TAB.get(self.tab)

    @property
    def ter_kind(self) -> str | None:
        return TER_KIND_BY_TAB.get(self.tab)

    @classmethod
    def create(
        cls, *, tab: TechOperationTab, display_text: str, search_text: str,
        source_sheet: str, sort_key: str, fields: dict[str, str], mirror_key: str = "", edited_in_erp: bool = False,
        cable_kind: str | None = None, ter_kind: str | None = None,
    ) -> TechOperationRecord:
        """`cable_kind` / `ter_kind` name the base within the family of `tab` (a cable base / «Терминалы» or
        «Наконечники»): the record goes to that base. Without them the record is in `tab` itself."""
        display = str(display_text or "").strip()
        if not display:
            raise ReferenceValidationError("Отображаемое значение техоперации обязательно")
        if cable_kind is not None:
            if tab not in CABLE_TABS:
                raise ReferenceValidationError("Список кабеля бывает только у строки кабелей")
            tab = cable_tab(cable_kind)
        if ter_kind is not None:
            if tab not in TERMINAL_TABS:
                raise ReferenceValidationError("Список «Терминалы / Наконечники» бывает только у строки БД.ТЕР")
            tab = ter_tab(ter_kind)
        clean_fields = {str(key): str(value or "").strip() for key, value in fields.items() if str(key).strip()}
        search = " ".join(f"{display} {search_text or ''} {' '.join(clean_fields.values())}".casefold().split())
        record = cls(
            uuid4(), tab, display, search, str(source_sheet or "").strip(),
            str(sort_key or display).strip(), clean_fields, mirror_key, edited_in_erp,
        )
        from .material_catalogs import prepare
        return prepare(record)


DUPLICATE_KEY_REASON = "В справочнике повторяющийся ключ"


def duplicate_keys(entries: Iterable[ReferenceEntry]) -> list[list[str]]:
    """The keys typed more than once in one map, as typed («chipdip.ru», «www.chipdip.ru»): one list per normalized
    key, in the order the rows came."""
    seen: dict[tuple[ReferenceKind, str], list[str]] = {}
    for entry in entries:
        seen.setdefault((entry.kind, entry.normalized_key), []).append(entry.key)
    return [keys for keys in seen.values() if len(keys) > 1]


def validate_entries(entries: tuple[ReferenceEntry, ...]) -> None:
    """One row per key in a map (REF-16, walk 21.12.2026): the refusal names every repeated key, so the person finds
    the rows to merge («В справочнике повторяющийся ключ: «chipdip.ru» ×2 — оставьте одну строку с этим ключом»)."""
    repeated = duplicate_keys(entries)
    if repeated:
        named = ", ".join(" = ".join(f"«{key}»" for key in dict.fromkeys(keys)) + f" ×{len(keys)}" for keys in repeated)
        raise ReferenceValidationError(f"{DUPLICATE_KEY_REASON}: {named} — оставьте одну строку с каждым ключом")


# SUPPLYMAP PortalRef: editable bases; СПР.КАБ and БД.ТК templates are view-only.
VIEW_ONLY_TABS = frozenset({TechOperationTab.KAB_COAX, TechOperationTab.KAB_AWG})
EDITABLE_TABS = frozenset(TechOperationTab) - VIEW_ONLY_TABS
VIEW_ONLY_BASES = ("spr_kab", "tk_templates")
MAX_ROW_EDITS = 200

# БД.ПРОВ sheet columns (SUPPLYMAP DbMirror.gs DB_MIRROR_NEW_) of all three cable lists together, in the order every list
# shows them (owner 23.10.2026: «сделай сортировку нормальную, чтобы своя инфа в своём месте»): identification,
# construction (core → insulation → screen → jacket → outer Ø), electrical, mechanics and conditions, supply, service.
# The same group order holds on screen, where the owner's own columns and the computed ones go into their group
# (frontend `cableColumnOrder.ts`).
_PROV_COLUMNS = (
    "Марка", "Цвет", "Цвета", "Тип провода", "Стандарт", "Производители",
    "AWG", "Сечение, мм2", "Число жил", "Жила: проволок × диаметр, мм", "Изоляция", "Экран", "Наружный диаметр, мм",
    "Волновое сопротивление, Ом", "Частота до, ГГц", "Напряжение, В", "Ток, А",
    "Масса, г/м", "Темп. от, °C", "Темп. до, °C",
    "Поставщик", "Цена посл., ₽/м без НДС", "Закупок",
    "Ссылка на datasheet", "Источник данных", "Категория",
)
# Each cable list has its own columns (owner 20.10.2026: «у каждого своя структура»): the sheet columns less those the
# list never fills on prod (20.10.2026) — a coax cable has no AWG, current or category, a монтажный wire no wave
# impedance or category, a многожильный cable no current. The owner's own columns come on top, per list
# (`ReferenceKind.CUSTOM_COLUMN`). The coax D1–D3 and the hook-up structure (series, conductor material, insulation
# thickness) are no БД.ПРОВ cells: they live in СПР.КАБ and `hookup_wires`.
# A монтажный wire has one colour per row (owner 20.10.2026: «каждый цвет своя строка»): its «Цвет» is one colour, the
# list «Цвета» (the colours of a multicore cable's cores, a coax jacket's colour) is no column of it.
# Cleaned 23.10.2026 (owner: «почистил мусорные столбцы?»; «если что-то заполняется на 3 % — это мусор для БД»): a column
# that says one thing for every row of the list (монтажный «Экран» = «нет», «Число жил» = 1), the old free text a
# structured column replaced (coax «Изоляция» → «Материал диэлектрика» + «Материал оболочки», «Экран» → «Материал
# экрана»; multicore «Изоляция» → «Материал изоляции жилы» + «Материал оболочки»; монтажный «Изоляция» = «Материал
# оболочки») and a column filled in ≤ 5 % of the list's rows (coax «Сечение» 0,5 %, монтажный «Ток» 4 %, multicore
# «Категория» and «Волновое сопротивление» 1 %) is no column of the list. A filled value stays in the record (and the
# readers — the harness catalogue, the coax materials, the kind rule — read it as before); the supply columns stay in
# every list however sparse (owner 19.10.2026).
_PROV_NEVER = {
    "coax": ("AWG", "Ток, А", "Категория", "Цвет", "Сечение, мм2", "Число жил", "Изоляция", "Экран"),
    "wire": ("Волновое сопротивление, Ом", "Категория", "Цвета", "Экран", "Число жил", "Изоляция", "Ток, А",
             "Частота до, ГГц"),
    "multi": ("Ток, А", "Цвет", "Категория", "Изоляция", "Волновое сопротивление, Ом", "Частота до, ГГц"),
}
# «Частота до, ГГц» of a coax cable (owner 25.10.2026: one frequency field, as at the connectors): the rated maximum
# operating frequency; empty — the card's `max_operating_ghz` stands in (the table and the VSWR norm read the same,
# `coax_vswr.cable_max_ghz`). Never the cut-off.
CABLE_MAX_GHZ_FIELD = "Частота до, ГГц"
# Removed 25.10.2026 (owner, at the «Колонки» of each list: «всё, что без галочки, удаляй, они не нужны уже», then per
# column): nothing stays hidden — a column is shown or removed. Every list loses the service and stale supply columns
# («Цена посл.», «Закупок», «Дата цены» — the price tooltip «Цена на <дата>» still reads it — and «Источник данных»);
# the coax cables also «Цвета» and «Напряжение» (one frequency «Частота до» instead), the многожильные «Цвета» (the
# jacket colour, 31 %); their core columns «Жила: проволок × диаметр» (97 %) and «Материал жилы» (100 %) stay.
# «Стандарт» stays everywhere it was (the passport prints it). A removed column is no column of the list:
# not in the table, «Колонки», the create form, the file of «Скачать для правки» or `columns_by_kind`. Its values stay
# in the records, and the readers (harness catalogue, the kind rule, item names, the price tooltip) read them as before;
# an existing row still takes a write to it (`CABLE_WRITABLE`: the row's card and editor, `import_rows`, the prod-write
# scripts), a new row — only to «Источник данных» (`CABLE_NEW_ROW_EXTRA`: provenance, appended by loads and journals).
_SUPPLY_DROPPED = ("Цена посл., ₽/м без НДС", "Закупок", "Дата цены", "Источник данных")
_PROV_DROPPED = {
    # 26.10.2026 the coax cables also «Тип провода» (owner: «тип провода в коаксиальных тоже удали» — it says «коаксиальный»
    # for the whole list; the kind rule still reads it)
    "coax": ("Цвета", "Напряжение, В", "Тип провода", *_SUPPLY_DROPPED),
    "wire": _SUPPLY_DROPPED,
    "multi": ("Цвета", *_SUPPLY_DROPPED),
    # the многожильные cells an ETHERNET row brings and the list does not show: the row's card shows and edits them
    "lan": ("Число жил", "Материал экрана", "Напряжение, В", "Масса, г/м", "Темп. от, °C", "Темп. до, °C", "Цвета",
            *_SUPPLY_DROPPED),
}
# «ETHERNET» (owner 25.10.2026: «интернетные вынести вообще в другую вкладку — новая вкладка, новая БД»): the LAN
# cables have their own columns, all of them shown (group order — frontend `cableColumnOrder.ts`): identification,
# category (Cat5e…), the screen code (U/UTP, F/UTP…), pairs, the core, materials, laying (inside / outside), outer Ø,
# supply. «Категория», «Экран», «Число пар», «Прокладка» are read from the type, the mark and «Число жил» where empty
# (`cables.lan_fill`, migration 0150). By the owner's rule (≤ 5 % filled — no column) the list has no «Волновое
# сопротивление» (1,7 % on prod, and 100 Ом for every row) and no «Ссылка» (0 %); the supply and material columns,
# the owner's own columns of the многожильные, are the list's own here.
_LAN_COLUMNS = (
    "Марка", "Тип провода", "Категория", "Стандарт", "Производители",
    "AWG", "Сечение, мм2", "Число пар", "Жила: проволок × диаметр, мм", "Материал жилы", "Материал изоляции жилы", "Экран",
    "Материал оболочки", "Прокладка", "Наружный диаметр, мм",
    "Поставщик", "Артикул поставщика", "Цена поставщика, ₽/м", "Ссылка на datasheet",
)
CABLE_DROPPED: dict[str, frozenset[str]] = {kind: frozenset(names) for kind, names in _PROV_DROPPED.items()}
# «Цвета жил» of a многожильный cable (owner 10.12.2026: «цвета многожильного провода не могу настроить»): the colours of
# its cores in core order, comma separated — «белый, коричневый, зелёный, жёлтый»; a two-colour core is «белый/синий»
# (base / stripe), a numbered black core «чёрный №3». The ETK generator fills the cores of the cable from it (frontend
# `coreSchemes.parseCoreList`); a card may still set its own colours on top. Only the многожильные have it: «Цвета» there
# was the jacket colour (removed 25.10.2026), a монтажный wire has one «Цвет» per row, a coax cable one core. The value
# lives in the record's JSON fields like every cell — a list column, no schema change.
CORE_COLORS_ORDER_FIELD = "Цвета жил"
_CORE_COLORS_AFTER = "Число жил"


def _with_core_colors(columns: tuple[str, ...]) -> tuple[str, ...]:
    at = columns.index(_CORE_COLORS_AFTER) + 1
    return (*columns[:at], CORE_COLORS_ORDER_FIELD, *columns[at:])


CABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    **{kind: tuple(name for name in _PROV_COLUMNS if name not in _PROV_NEVER[kind] and name not in CABLE_DROPPED[kind])
       for kind in CABLE_KIND_VALUES if kind != "lan"},
    "lan": _LAN_COLUMNS,
}
CABLE_COLUMNS["multi"] = _with_core_colors(CABLE_COLUMNS["multi"])
# What a row of the list takes a write to: its columns and the removed ones (an existing row — edit, load, file).
CABLE_WRITABLE: dict[str, tuple[str, ...]] = {
    kind: (*CABLE_COLUMNS[kind], *_PROV_DROPPED[kind]) for kind in CABLE_KIND_VALUES
}
CABLE_NEW_ROW_EXTRA = ("Источник данных",)  # a removed column a new row of a load may still fill (provenance)


def cable_list_own(kind: str, own: Iterable[str]) -> list[str]:
    """The owner's own columns of a cable list less the removed ones (`CABLE_DROPPED`)."""
    return [name for name in own if name not in CABLE_DROPPED[kind]]


# БД.КОАКС sheet columns that are no column of the table any more (owner 23.10.2026: «если что-то заполняется на 3 % —
# это мусор для БД»): «L+», «L-», «Программа» (0 %), «Габариты» (3,5 %), «Материал корпуса» (2 %). Values stay in the
# records; the ETK generator reads L+ / L− / program from its own fields (`lPlus`, `lMinus`, `program`) as before.
# 25.10.2026 (owner, «Колонки» of the table: «всё, что без галочки, удаляй»): «Пол», «Исполнение», «Полярность»,
# «Монтаж», «Дата цены», «Примечание», «Источник данных» — the card of a connector still shows them, the quick filters
# «Штекеры / Гнёзда / Угловые» read «Пол» / «Исполнение» (or the type) as before, «Цена» keeps «Цена на <дата>».
COAX_DROPPED_COLUMNS = frozenset({"L+", "L-", "L−", "Программа", "Габариты", "Материал корпуса",
                                  "Пол", "Исполнение", "Полярность", "Монтаж", "Дата цены", "Примечание",
                                  "Источник данных"})


# --- «Монтажные провода»: one row per colour (owner 20.10.2026: «имелось ввиду каждый цвет своя строка») ---
# A wire row is identified by its mark AND its colour (`wire_identity`): «НВ-4 0,20 красный» and «НВ-4 0,20 синий» are two
# rows with the same values but the colour and the seller's offer (`WIRE_ROW_OWN`); every other cell is the mark's and
# is kept equal across its colours (`application._same_wire_mark`). A reader that finds a wire by its mark alone takes
# any row of it; with a colour known — the row of that colour (`pick_wire_row`).
WIRE_COLOR_FIELD = "Цвет"
CORE_COLORS_FIELD = "Цвета"
WIRE_ROW_OWN = frozenset({
    "Марка", WIRE_COLOR_FIELD, "Поставщик", "Артикул поставщика", "Ссылка", "Цена поставщика, ₽/м", "Дата цены",
    "Цена посл., ₽/м без НДС", "Закупок", "Источник данных",
})
WIRE_ONE_COLOR_REASON = "«Цвет»: один цвет на строку — другой цвет монтажного провода добавьте своей строкой"


def color_key(value: object) -> str:
    """A colour compared without case, «ё» and extra spaces: «Жёлто-зелёный» = «желто-зеленый»."""
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def split_colors(text: object) -> list[str]:
    """«чёрный, красный; белый» → the colours in their order, as typed (trimmed), a repeat (`color_key`) dropped."""
    seen: set[str] = set()
    colors: list[str] = []
    for piece in re.split(r"[,;]", str(text or "")):
        color = " ".join(piece.split())
        if color and color_key(color) not in seen:
            seen.add(color_key(color))
            colors.append(color)
    return colors


def check_wire_color(value: object) -> None:
    if len(split_colors(value)) > 1:
        raise ReferenceValidationError(WIRE_ONE_COLOR_REASON)


def wire_identity(fields: Mapping[str, str], mark: str | None = None) -> tuple[str, str]:
    """(mark key, colour key) — the natural key of a монтажный wire row."""
    return cable_key(fields.get("Марка") if mark is None else mark), color_key(fields.get(WIRE_COLOR_FIELD))


def wire_twin_key(fields: Mapping[str, str], mark: str | None = None) -> tuple[str, str]:
    """`wire_identity` with the size of the mark folded (`cable_twin_key`): a second «АУД 0.5» blue beside «АУД 0,5»."""
    return cable_twin_key(fields.get("Марка") if mark is None else mark), color_key(fields.get(WIRE_COLOR_FIELD))


NO_MARK_REASON = "Марка: заполните — кабель без марки не найти и не заказать"
WIRE_KEY_MAX = 200


def _wire_key(key: str) -> str:
    """A key as its column holds it: a longer one ends in its fingerprint (as `technology.part_keys` does)."""
    return key if len(key) <= WIRE_KEY_MAX else f"{key[:135]}#{sha256(key.encode('utf-8')).hexdigest()}"


def wire_row_keys(fields: Mapping[str, str], mark: str) -> tuple[str, str]:
    """`wire_twin_key` as «Монтажные провода» store it: `wire_records.mark_twin_key` and `color_key`, UNIQUE together («no
    colour» is a value too). Changed — a new migration fills both columns anew: 0284 holds a frozen copy, its test compares."""
    mark_key, color = wire_twin_key(fields, mark)
    return _wire_key(mark_key), _wire_key(color)


def wire_color_words(fields: Mapping[str, str]) -> str:
    color = str(fields.get(WIRE_COLOR_FIELD) or "").strip()
    return f"цвета «{color}»" if color else "без цвета"


def wire_taken_words(mark: str, fields: Mapping[str, str]) -> str:
    return f"Провод «{mark}» {wire_color_words(fields)} уже есть — у каждого цвета марки одна строка"


def wire_color_rows(fields: Mapping[str, str]) -> list[dict[str, str]]:
    """A монтажный wire row that still holds its colours as a list («Цвета», the mirror sheet) → one row per colour,
    every other cell the same; «Цвета» becomes «Цвет» in place (the column order kept), an empty list — one row with an
    empty «Цвет». A row without «Цвета», or with its own «Цвет» filled, is left as it is."""
    if CORE_COLORS_FIELD not in fields or str(fields.get(WIRE_COLOR_FIELD) or "").strip():
        return [dict(fields)]
    return [{(WIRE_COLOR_FIELD if key == CORE_COLORS_FIELD else key): (color if key == CORE_COLORS_FIELD else value)
             for key, value in fields.items() if key != WIRE_COLOR_FIELD}
            for color in split_colors(fields.get(CORE_COLORS_FIELD)) or [""]]


def pick_wire_row(rows: Iterable[Mapping[str, str]], color: object = "") -> Mapping[str, str] | None:
    """The row of one mark a reader takes: the one of `color` when given and there, else the first (the rows of a mark
    share every cell but the colour and the offer, so any of them gives the same values)."""
    rows = list(rows)
    wanted = color_key(color)
    if wanted:
        for row in rows:
            if color_key(row.get(WIRE_COLOR_FIELD)) == wanted:
                return row
    return rows[0] if rows else None


def cable_fields(columns: Iterable[str], fields: Mapping[str, str], pad: Iterable[str] = ()) -> dict[str, str]:
    """The fields of a БД.ПРОВ row shaped to its list `columns`: a filled value always stays (in any column), an empty
    cell stays only in a column of the list. `pad` — columns of the list given to the row empty when it lacks them
    (they come first)."""
    allowed = set(columns)
    kept = {key: value for key, value in fields.items() if key in allowed or str(value or "").strip()}
    return {**{name: "" for name in pad if name in allowed}, **kept}


# Column schema of the sheet-header bases (SUPPLYMAP DbMirror.gs DB_MIRROR_NEW_). Fields of these bases are keyed by
# the sheet header, so an empty tab can still offer a «+ Запись» form. op/ob/ter/coax fields are internal keys.
# БД.ПРОВ: the sheet columns of the cable lists (each list's own — `CABLE_COLUMNS`).
BASE_COLUMNS = {
    TechOperationTab.WIRE: _PROV_COLUMNS,
    TechOperationTab.MATERIAL: (
        "Наименование", "Группа", "Производитель", "Серия", "Размер до, мм", "Размер после, мм", "Коэф. усадки",
        "Цвет", "Клеевой слой", "Материал", "Темп. от, °C", "Темп. до, °C", "Ед. изм.", "Закупок", "Цена посл., ₽ без НДС",
        "Поставщик", "Ссылка на datasheet", "Источник данных",
    ),
}
# The v14 GAS snapshot never carries these; a snapshot without them must not wipe portal-edited rows.
# Same for СПР.КАБ (REF-SPRKAB): only the mirror carries it.
# Every cable base has the БД.ПРОВ sheet header as its base columns (the load of the sheet, the file); what a base shows
# is its own `CABLE_COLUMNS[kind]`.
BASE_COLUMNS.update({tab: _PROV_COLUMNS for tab in CABLE_TABS})
BASE_COLUMNS[TechOperationTab.HEAT_SHRINK] = tuple(name for name in BASE_COLUMNS[TechOperationTab.MATERIAL]
    if name not in ("Закупок", "Цена посл., ₽ без НДС"))
BASE_COLUMNS[TechOperationTab.COVERING] = tuple(name for name in BASE_COLUMNS[TechOperationTab.HEAT_SHRINK]
    if name not in ("Коэф. усадки", "Клеевой слой"))
# Catalog properties live in the independent table's JSON payload, like its dimensions.
BASE_COLUMNS[TechOperationTab.HEAT_SHRINK] += SHRINK_TEMPERATURE_COLUMNS
# Tabs whose table accepts the owner's own columns («+ Столбец»): every cable base (each its own, 20.10.2026),
# БД.МАТ, БД.КОАКС, «Терминалы», «Наконечники» (28.10.2026) and БД.ОП (14.10.2026, «Операции» shows them beside the
# code). БД.ОБ has none: its list is one row per model.
CUSTOM_COLUMN_TABS = (*CABLE_TABS, *MATERIAL_TABS, TechOperationTab.COAX, *TERMINAL_TABS,
                      TechOperationTab.OPERATION, *EQUIPMENT_TABS)
MAX_COLUMN_NAME = 60


def custom_column_prefix(tab: TechOperationTab) -> str:
    """Key prefix of the owner's columns of a tab (`ReferenceKind.CUSTOM_COLUMN`): «mat:», «cab_coax:», «lug:» — every
    tab of «База данных» is its own table, a column of one is never a column of another (owner 28.10.2026; migration
    0165 turned the list keys «prov:<kind>:» / «ter:lug:» into the tab keys)."""
    return f"{tab.value}:"


# The tables a БД.Технология snapshot without them leaves as they are (a mirror reload of the sheet tables only).
SHEET_TABLE_TABS = (*CABLE_TABS, *MATERIAL_TABS, TechOperationTab.KAB_COAX, TechOperationTab.KAB_AWG)


def _clean_cell(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith("="):
        raise ReferenceValidationError("Формулы вводить нельзя")
    return text


# --- «Склад → база данных»: the journal of stock articles taken into a record (T14, 13.10.2026) ---

class StockLinkEvent(str, Enum):
    LINKED = "linked"  # the stock article is tied to an existing record; the record does not change
    CREATED = "created"  # a new record made from the stock article
    UPDATED = "updated"  # fields of an existing record changed from the stock article


@dataclass(frozen=True)
class StockArticle:
    """One warehouse lot as the journal keeps it: a snapshot (the lot may be renamed later, the row stays as it was)."""
    lot_id: UUID
    warehouse: str
    grn: str
    package: str
    article: str
    name: str


@dataclass(frozen=True)
class StockLinkChange:
    field: str
    old: str
    new: str


@dataclass(frozen=True)
class StockLinkEntry:
    id: UUID
    occurred_at: datetime
    event: StockLinkEvent
    article: StockArticle
    # The record as it was right after the event. `record_id` is None once the record is gone (a mirror reload
    # deletes rows it does not keep); the tab and the text stay, so the row still says what was linked.
    record_id: UUID | None
    record_tab: TechOperationTab
    record_text: str
    changes: tuple[StockLinkChange, ...]
    actor_id: UUID
    actor_name: str


# --- The title a list shows for a record field (frontend `referenceLabels.ts` `fieldTitle`) ---
# A copy of `FIELD_TITLES`, `HEADERS` and `WORDS` there (`test_reference_value_checks.py` keeps the two equal): «+ Столбец»
# compares a new name with the titles people see (REF-03: «Серия» was taken as new next to «Series» shown as «Серия»),
# and a refused value names its field the way the record window does, so the reason lands under that field.
FIELD_TITLES: dict[str, str] = {
    "baseValue": "Для базы", "obType": "Тип",
    "opNumber": "Номер", "opName": "Название", "tOp": "Время операции, с", "tPrep": "Время подготовки, с",
    "tMachine": "Время машины, с/оп; с/м", "opProfession": "Профессия", "opGrade": "Разряд",
    "terManufacturer": "Производитель", "terSeries": "Серия", "terComponent": "Наименование", "connType": "Тип разъёма",
    "terType": "Тип контакта", "artISL": "Артикул ISL", "artSAG": "Артикул SAG", "terArticle": "Артикул контакта",
    "terLPlus": "L+", "terLMinus": "L−", "terStep": "Шаг", "terApplicator": "Аппликатор",
    "terStrip": "Длина зачистки, мм", "terCrimpHeight": "Высота обжима проводника, мм",
    "terPullForceMin": "Усилие обрыва от, Н", "terPullForceMax": "Усилие обрыва до, Н",
    "awgFrom": "От AWG", "awgTo": "До AWG", "mm2From": "Сечение от, мм²", "mm2To": "Сечение до, мм²", "terGender": "Пол",
    "terArticleBag": "Артикул BAG (россыпь)", "terMaterial": "Материал / покрытие", "terMaxCurrent": "Макс. ток, А",
    "terDatasheet": "Даташит", "terInsCrimpHeight": "Высота обжима изоляции, мм",
    "terInsOdFrom": "Диаметр изоляции от, мм", "terInsOdTo": "Диаметр изоляции до, мм",
    "coaxArticle": "Артикул", "coaxType": "Тип/серия", "coaxMfr": "Производитель", "supplier": "Поставщик",
    "coaxWire": "Провод", "program": "Программа",
}
HEADER_TITLES: dict[str, str] = {
    "product name": "Наименование",
    "series": "Серия",
    "наменование": "Наименование",
    "cрок окупаемости, мес.": "Срок окупаемости, мес.",
    "максисмальная сила тока, а": "Макс. ток, А",
    "шаг разьема": "Шаг разъёма, мм",
    "шаг разъема": "Шаг разъёма, мм",
    "ссылка на datasheet на сайте производителя": "Даташит на сайте производителя",
    "ссылка на datasheet": "Ссылка на даташит",
    "потребление,вват/ч": "Потребление, Вт",
}
# (pattern, words, how many: 1 — the first, 0 — every; JS `/g`)
_HEADER_WORDS: tuple[tuple[re.Pattern[str], str, int], ...] = (
    (re.compile(r"\(REEL\)", re.IGNORECASE), "(катушка)", 1),
    (re.compile(r"\(BAG\)", re.IGNORECASE), "(пакет)", 1),
    (re.compile(r"\bDATASHEET\b", re.IGNORECASE), "даташит", 1),
    (re.compile(r", N$"), ", Н", 1),
    (re.compile(r"разьем", re.IGNORECASE), "разъём", 0),
    (re.compile(r"разъема", re.IGNORECASE), "разъёма", 0),
    (re.compile(r"мм2(?![0-9])"), "мм²", 0),
)


def clean_header(header: object) -> str:
    """`referenceLabels.ts` `cleanHeader`: no line breaks or double spaces, no space before a comma."""
    return re.sub(r"\s+,", ",", re.sub(r"\s+", " ", str(header or ""))).strip()


def shown_title(field_name: object) -> str:
    """`referenceLabels.ts` `fieldTitle`: a schema key's title, else the sheet header in Russian words."""
    name = str(field_name or "")
    if name in FIELD_TITLES:
        return FIELD_TITLES[name]
    clean = clean_header(name)
    title = HEADER_TITLES.get(clean.lower())
    if title is None:
        title = clean
        for pattern, words, count in _HEADER_WORDS:
            title = pattern.sub(words, title, count=count)
    return title


# --- Measured values and yes/no cells of БД.ТЕР, «Наконечники» and БД.КОАКС (REF-01 / REF-15, walk 21.12.2026) ---
# `technology.checked_numbers` checks the plain numbers the generator reads (зачистка, L±, AWG, мм²); a crimp height, a pull
# force, a current, an impedance or a frequency is text from the makers' sheets («24 AWG: 0,95–1,05 / 22 AWG: 1,0–1,1»,
# «1,4 мм ±0,05», «DC–6 ГГц», «single-wire-seal 964971-1, insulation-Ø 1,2 - 1,6 мм»). The rule is LENIENT on purpose
# (coordinator 21.12.2026): it stops junk — no number at all («abc»), a negative number («-5»), only zeros where the value
# must be > 0 («0», «0,0»), «нет данных» written as a value («н/д», «N/A», «-») — and lets every maker's note with a number
# through. Only a cell the write CHANGES is checked: a stored value stays readable, shown and editable, and a write of
# ANOTHER cell of its row saves; a PATCH back to an old value without any number is refused like any new one.
# The yes/no cells («Пневма Автомат», «ОТР», «С зачисткой») keep the sheet's TRUE / FALSE; «да» / «нет» typed are stored so.
MEASURE, YES_NO = "measure", "yes_no"
NO_DATA_REASON = "Нет данных — оставьте поле пустым"
YES_NO_EXPECTED = "да или нет"
_YES = frozenset({"true", "да", "yes"})
_NO = frozenset({"false", "нет", "no"})
_NO_DATA = frozenset({"н/д", "н.д.", "нд", "n/a", "na", "-", "—", "–", "−", "нет данных", "нет"})


@dataclass(frozen=True)
class ValueCheck:
    """`title` names the check (the counting script, the PR); a refusal names the changed field by `shown_title`.
    `keys` — the schema values of the check, `header` — the sheet columns (`clean_header`, lower case) it covers."""
    title: str
    tabs: frozenset[TechOperationTab]
    keys: frozenset[str]
    header: re.Pattern[str]
    kind: str
    zero: bool = False  # 0 is a value (a contact flush with the face: «0,00…0,25»), not «nothing»
    limit: int | None = None  # past it the number is a slip of the hand, in the unit of the field

    def fields(self, names: Iterable[str]) -> list[str]:
        """The record fields of the check, sheet columns first (the record window edits those)."""
        found = [name for name in names if name in self.keys or self.header.search(clean_header(name).lower())]
        return sorted(found, key=lambda name: name in self.keys)


_TERMINALS = frozenset({TechOperationTab.TERMINAL, TechOperationTab.LUG})
_COAX = frozenset({TechOperationTab.COAX})
VALUE_CHECKS: tuple[ValueCheck, ...] = (
    ValueCheck("Высота обжима проводника", _TERMINALS, frozenset({"terCrimpHeight"}),
               re.compile(r"^(высота обжима проводника|crimp height conductor$|crimp height$)"), MEASURE, limit=100),
    ValueCheck("Высота обжима изоляции", _TERMINALS, frozenset({"terInsCrimpHeight"}),
               re.compile(r"^(высота обжима изоляц|insulation crimp height)"), MEASURE, limit=100),
    ValueCheck("Усилие обрыва", _TERMINALS, frozenset({"terPullForceMin", "terPullForceMax"}),
               re.compile(r"^(усилие обрыва|pull force|pull test|pull-off force)"), MEASURE, limit=100_000),
    ValueCheck("Макс. ток", _TERMINALS, frozenset({"terMaxCurrent"}),
               re.compile(r"^(макс\S* (сила )?тока|максимальный ток|max current)"), MEASURE, limit=10_000),
    ValueCheck("Пневма Автомат", _TERMINALS, frozenset(), re.compile(r"^пневма"), YES_NO),
    ValueCheck("ОТР", _TERMINALS, frozenset(), re.compile(r"^отр$"), YES_NO),
    ValueCheck("С зачисткой", _TERMINALS, frozenset(), re.compile(r"^с зачисткой$"), YES_NO),
    ValueCheck("Волновое сопротивление", _COAX, frozenset(), re.compile(r"^волновое сопротивление"), MEASURE, limit=10_000),
    ValueCheck("Частота до", _COAX, frozenset(), re.compile(r"^частота до"), MEASURE, limit=1_000_000),
    ValueCheck("Заглубление контакта", _COAX, frozenset(), re.compile(r"^заглубление контакта, мм"), MEASURE, zero=True, limit=100),
)
# «От» / «До» of one value (REF-W18): (the schema values, the sheet columns). AWG is not here —
# its number falls as the wire grows, and the sheet writes both orders; the insulation Ø — `terminal_card_problems`.
_RANGES = (
    (("mm2From", "mm2To"), ("От мм2", "До мм2")),
    (("terPullForceMin", "terPullForceMax"), ("", "")),
)
_PLAIN_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def _range_problems(tab: TechOperationTab, before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    """«От» above «До» where the write changes either and both are plain numbers — a legacy pair saves as it is."""
    if tab not in _TERMINALS:
        return []
    problems = []
    for keys, columns in _RANGES:
        def pair(fields: Mapping[str, str], keys=keys, columns=columns) -> list[str]:
            return [str(fields.get(key) or fields.get(column) or "").strip() for key, column in zip(keys, columns)]
        low, high = pair(after)
        if [low, high] == pair(before) or not (_PLAIN_NUMBER.fullmatch(low) and _PLAIN_NUMBER.fullmatch(high)):
            continue
        if Decimal(low.replace(",", ".")) > Decimal(high.replace(",", ".")):
            problems.append(f"{shown_title(columns[0] if columns[0] in after else keys[0])}: «от» {low} больше «до» {high}")
    return problems

_MEASURE_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_MINUS = re.compile(r"[-−]\s*(?=\d)")  # an ASCII hyphen or a minus sign before a digit; an en / em dash is a range


# «N AWG» — the size a value is for, not the value: «22 AWG», «28–22 AWG», «AWG 22»; `_SECTION` — the size with the colon
# its value follows («18 AWG (0,75 мм²): …», «0,22 мм2: …»).
_AWG_SIZE = (r"(?:(?<![\d.,])\d{1,2}(?:\s*[-–—…]\s*\d{1,2})?\s*AWG"
             r"|AWG\s*#?\s*\d{1,2}(?![.,]?\d)(?:\s*[-–—…]\s*\d{1,2}(?![.,]?\d))?)")
_AWG = re.compile(_AWG_SIZE, re.IGNORECASE)
_SECTION = re.compile(rf"(?P<size>{_AWG_SIZE}|(?<![\d.,])\d+(?:[.,]\d+)?(?:\s*[-–—+…]\s*\d+(?:[.,]\d+)?)*\s*мм[2²])\s*(?:\([^()]*\))?\s*:",
                      re.IGNORECASE)
_TOLERANCE = re.compile(r"\+\s*/\s*[-−–]|\+\s*[-−–](?=\s*\d)")


def measure_text(value: object) -> str:
    """A measured value as it is stored: a tolerance typed «+/-» or «+-» is «±» — the one sign its readers know."""
    return _TOLERANCE.sub("±", str(value or ""))


def _measured(text: str, zero: bool, limit: int | None) -> str | None:
    numbers = [Decimal(number.replace(",", ".")) for number in _MEASURE_NUMBER.findall(_AWG.sub(" ", text))]
    if not numbers:
        return f"нужно число {'не меньше' if zero else 'больше'} нуля (можно диапазон, допуск, по сечениям)"
    if not zero and all(number == 0 for number in numbers):
        return "нужно число больше нуля"
    # a maker's note may hold a part number («single-wire-seal 964971-1, Ø 1,2 - 1,6 мм»): only a value with nothing
    # else in it is too large
    if limit is not None and min(number for number in numbers if zero or number) > limit:
        return f"слишком большое число — проверьте (бывает до {limit})"
    return None


def measure_problem(value: object, zero: bool = False, limit: int | None = None) -> str | None:
    """Why a measured value is junk, None — it reads. Junk: «нет данных» as a value, no number at all (the 22 of «22 AWG»
    is not one), a size with no number after its colon («22 AWG: abc»; «24 AWG: —» — no data for that size — reads), a
    negative number (a minus before a digit that follows no number, letter or «±»: «-5», «24 AWG: -1», «(−2)»; «1,2 - 1,6»,
    «964971-1», «DC-6» are no negatives), only zeros where > 0 is required (`zero` — the value may be 0), a number
    past `limit` («999999999»)."""
    text = measure_text(value).replace("\\n", "\n").strip()
    if " ".join(text.casefold().split()) in _NO_DATA:
        return NO_DATA_REASON
    for minus in _MINUS.finditer(text):
        before = text[:minus.start()].rstrip()
        if not before or not (before[-1].isalnum() or before[-1] == "±"):
            return f"число не может быть отрицательным — нужно {'не меньше' if zero else 'больше'} нуля"
    sections = list(_SECTION.finditer(text))
    for section, following in zip(sections, [*sections[1:], None]):
        held = text[section.end():following.start() if following else len(text)].strip(" \n\t/;,")
        if held.casefold() not in _NO_DATA and (reason := _measured(held, zero, limit)) is not None:
            return f"{' '.join(section['size'].split())}: {reason}"
    return None if sections else _measured(text, zero, limit)


def yes_no_value(value: object) -> str | None:
    """A yes/no cell as the sheet keeps it: TRUE / FALSE; «да» / «нет» typed are read too. None — neither."""
    folded = str(value or "").strip().casefold()
    return "TRUE" if folded in _YES else "FALSE" if folded in _NO else None


def value_problem(check: ValueCheck, value: object) -> str | None:
    """The reason `value` breaks `check` (after the field's title and a colon), None — it does not."""
    text = str(value or "").strip()
    if not text:
        return None
    if check.kind == YES_NO:
        return None if yes_no_value(text) is not None else f"{YES_NO_EXPECTED} или пусто, а не «{_quoted(text)}»"
    reason = measure_problem(text, check.zero, check.limit)
    if reason is None or reason == NO_DATA_REASON:
        return reason
    return f"{reason}, а не «{_quoted(text)}»"


def _quoted(text: str) -> str:
    """A refused value in the reason: on one line, no «;» (the record window splits reasons by «; »)."""
    return " ".join(text.replace(";", ",").split())


def checked_values(tab: TechOperationTab, before: Mapping[str, str], after: Mapping[str, str],
                   twins: Mapping[str, Iterable[str]] | None = None) -> tuple[dict[str, str], list[str]]:
    """The measured values and yes/no cells of a write (`VALUE_CHECKS`): each field CHANGED from `before` to `after` must
    be empty or pass its check — one reason per check, naming the field («Высота обжима проводника, мм: …»).
    `twins` — field → its equal-value twins (БД.ТЕР: a schema value and its sheet column, `technology.terminal_field_twins`):
    a value the field's own twin already held is no change (a load of rows stored before the contact card fills the
    schema value from its column); a value of ANOTHER field of the check is checked as any.
    Returns `after` with the changed yes/no cells written TRUE / FALSE and a typed «+/-» written «±», and the reasons."""
    fields, problems = dict(after), []
    own = {name: set(group) for group in (twins or {}).values() for name in group}
    for check in VALUE_CHECKS:
        if tab not in check.tabs:
            continue
        for name in check.fields(after):
            text = str(after.get(name) or "").strip()
            held = {str(before.get(twin) or "").strip() for twin in own.get(name, ()) if twin != name}
            if not text or text == str(before.get(name) or "").strip() or text in held:
                continue
            if (reason := value_problem(check, text)) is not None:
                problems.append(f"{shown_title(name)}: {reason}")
                break
            fields[name] = yes_no_value(text) or text if check.kind == YES_NO else measure_text(text)
    # REF-W15: «Раздел оболочек» is saved as any cell — a changed one is empty («Авто») or one of the choices of the
    # group command (`set_covering_group`)
    group = str(after.get(OVERRIDE_FIELD) or "").strip()
    if tab in MATERIAL_TABS and group and group != str(before.get(OVERRIDE_FIELD) or "").strip() and group not in OVERRIDE_CHOICES:
        problems.append(f"{OVERRIDE_FIELD}: {', '.join(OVERRIDE_CHOICES)}")
    return fields, [*problems, *_range_problems(tab, before, after)]
